import os

from dotenv import load_dotenv

load_dotenv()


class Settings:
    """项目配置。"""

    DEEPSEEK_API_KEY: str = os.getenv(
        "DEEPSEEK_API_KEY",
        "",
    )

    DEEPSEEK_BASE_URL: str = os.getenv(
        "DEEPSEEK_BASE_URL",
        "https://api.deepseek.com/v1",
    )

    DEEPSEEK_MODEL: str = os.getenv(
        "DEEPSEEK_MODEL",
        "deepseek-flash",
    )

    AGENT_TIMEOUT_SECONDS: int = int(
        os.getenv("AGENT_TIMEOUT_SECONDS", "60")
    )

    AGENT_MAX_RETRIES: int = int(
        os.getenv("AGENT_MAX_RETRIES", "1")
    )


settings = Settings()