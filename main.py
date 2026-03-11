import json
import logging
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

import requests
import tweepy

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
ACCOUNTS_PATH = BASE_DIR / "accounts.txt"
POSTS_PATH = BASE_DIR / "posts.txt"
PROXY_PATH = BASE_DIR / "proxy.txt"
LOGS_PATH = BASE_DIR / "logs.txt"


@dataclass
class Account:
    api_key: str
    api_secret: str
    access_token: str
    access_token_secret: str
    raw: str

    def masked_id(self) -> str:
        token_preview = self.access_token[:4] + "..." if self.access_token else "unknown"
        return f"api_key={self.api_key[:4]}..., token={token_preview}"


def setup_logger() -> logging.Logger:
    logger = logging.getLogger("twitter_autoposter")
    logger.setLevel(logging.INFO)

    formatter = logging.Formatter("[%(asctime)s] %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")

    file_handler = logging.FileHandler(LOGS_PATH, encoding="utf-8")
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    logger.handlers.clear()
    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)

    return logger


def load_config() -> Dict[str, int]:
    default_config = {
        "min_delay": 300,
        "max_delay": 900,
        "account_selection": "round_robin",
        "retry_attempts": 2,
        "retry_delay": 15,
        "no_posts_delay": 300,
    }

    if not CONFIG_PATH.exists():
        return default_config

    with CONFIG_PATH.open("r", encoding="utf-8") as file:
        user_config = json.load(file)

    config = {**default_config, **user_config}

    min_delay = int(config["min_delay"])
    max_delay = int(config["max_delay"])
    if min_delay < 0 or max_delay < 0 or min_delay > max_delay:
        raise ValueError("Invalid delay settings in config.json")

    return config


def load_accounts() -> List[Account]:
    if not ACCOUNTS_PATH.exists():
        return []

    accounts: List[Account] = []
    with ACCOUNTS_PATH.open("r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line:
                continue
            parts = line.split(":")
            if len(parts) != 4:
                continue
            account = Account(*parts, raw=line)
            accounts.append(account)
    return accounts


def load_posts() -> List[str]:
    if not POSTS_PATH.exists():
        return []

    with POSTS_PATH.open("r", encoding="utf-8") as file:
        return [line.strip() for line in file if line.strip()]


def save_posts(posts: List[str]) -> None:
    with POSTS_PATH.open("w", encoding="utf-8") as file:
        for post in posts:
            file.write(post + "\n")


def load_proxy() -> Optional[str]:
    if not PROXY_PATH.exists():
        return None

    with PROXY_PATH.open("r", encoding="utf-8") as file:
        for line in file:
            proxy = line.strip()
            if proxy:
                return proxy
    return None


def build_api(account: Account, proxy: Optional[str]) -> tweepy.API:
    auth = tweepy.OAuth1UserHandler(
        consumer_key=account.api_key,
        consumer_secret=account.api_secret,
        access_token=account.access_token,
        access_token_secret=account.access_token_secret,
    )
    api = tweepy.API(auth, wait_on_rate_limit=False)

    if proxy:
        session = requests.Session()
        session.proxies.update({"http": proxy, "https": proxy})
        api.session = session

    return api


def post_tweet(api: tweepy.API, text: str) -> None:
    api.update_status(status=text)


def attempt_post(
    account: Account,
    text: str,
    retry_attempts: int,
    retry_delay: int,
    proxy: Optional[str],
    logger: logging.Logger,
) -> bool:
    for attempt in range(1, retry_attempts + 2):
        try:
            api = build_api(account, proxy)
            post_tweet(api, text)
            return True
        except tweepy.errors.TooManyRequests as error:
            logger.error("Account %s rate limit: %s", account.masked_id(), error)
            return False
        except tweepy.errors.Unauthorized as error:
            logger.error("Account %s invalid credentials: %s", account.masked_id(), error)
            return False
        except (tweepy.TweepyException, requests.RequestException) as error:
            if attempt <= retry_attempts:
                logger.error(
                    "Account %s post failed (attempt %d/%d): %s. Retrying in %ss",
                    account.masked_id(),
                    attempt,
                    retry_attempts + 1,
                    error,
                    retry_delay,
                )
                time.sleep(retry_delay)
            else:
                logger.error(
                    "Account %s post failed after %d attempts: %s",
                    account.masked_id(),
                    retry_attempts + 1,
                    error,
                )
                return False
    return False


def choose_account(accounts: List[Account], mode: str, pointer: int) -> int:
    if mode == "random":
        return random.randrange(len(accounts))
    return pointer % len(accounts)


def main() -> None:
    logger = setup_logger()

    try:
        config = load_config()
    except Exception as error:
        raise RuntimeError(f"Cannot load config: {error}") from error

    accounts = load_accounts()
    if not accounts:
        logger.error("No valid accounts in accounts.txt")
        return

    proxy = load_proxy()
    if proxy:
        logger.info("Proxy enabled")

    pointer = 0

    logger.info("Autoposter started with %d account(s)", len(accounts))
    while True:
        posts = load_posts()
        if not posts:
            logger.warning("No posts available in posts.txt")
            time.sleep(int(config["no_posts_delay"]))
            continue

        account_index = choose_account(accounts, str(config["account_selection"]).lower(), pointer)
        account = accounts[account_index]
        pointer += 1

        text = random.choice(posts)

        ok = attempt_post(
            account=account,
            text=text,
            retry_attempts=int(config["retry_attempts"]),
            retry_delay=int(config["retry_delay"]),
            proxy=proxy,
            logger=logger,
        )

        if ok:
            posts.remove(text)
            save_posts(posts)
            logger.info("Account %s posted: %s", account.masked_id(), text)

        delay = random.randint(int(config["min_delay"]), int(config["max_delay"]))
        logger.info("Sleeping for %s seconds", delay)
        time.sleep(delay)


if __name__ == "__main__":
    main()
