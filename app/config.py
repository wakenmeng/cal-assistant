from functools import lru_cache

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    # LLM. Any provider string that langchain's init_chat_model understands.
    model: str = "openai:gpt-6.1-sol"
    # Reasoning effort passed to the model (low | medium | high).
    model_effort: str | None = "medium"

    # Live voice (OpenAI Realtime). Needs OPENAI_API_KEY, whatever MODEL is.
    voice_model: str = "gpt-realtime-2.1-mini"
    # gpt-live-transcribe writes words while you are still talking, but mishears accents and noise about twice as often.
    transcribe_model: str = "gpt-transcribe"
    voice_name: str = "marin"
    # How soon a pause counts as "finished": low waits longest, then medium, high.
    voice_eagerness: str = "low"

    # cal.com. Leave the key empty to run against the in-memory fake calendar.
    cal_api_key: str = ""
    # DEMO=1 uses the in-memory calendar with sample people even when a key is set.
    demo: bool = False
    cal_api_base: str = "https://api.cal.com/v2"
    # Event type used for new bookings. If empty, the first event type on the account is used.
    cal_event_type_id: int | None = None

    # The calendar owner's time zone. All times the model sees are in this zone.
    user_timezone: str = "America/Los_Angeles"

    # Local state: conversation checkpoints and long-term memory (contacts).
    db_path: str = "data/assistant.db"
    # How often the local bookings cache re-syncs from cal.com; 0 turns background sync off.
    calendar_sync_seconds: int = 60

    @property
    def use_fake_calendar(self) -> bool:
        return self.demo or not self.cal_api_key


@lru_cache
def get_settings() -> Settings:
    load_dotenv()  # so provider SDKs see ANTHROPIC_API_KEY / LANGFUSE_* too
    return Settings()
