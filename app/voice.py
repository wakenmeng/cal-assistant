"""Live voice over the OpenAI Realtime API.

One WebRTC connection between the browser and OpenAI does the audio work: it hears the user, decides when
they have finished a thought (semantic turn detection), transcribes, and reads replies aloud. It never
answers on its own (`create_response: False`): every reply comes from the LangGraph agent, so the calendar
rules and confirm cards are the same for voice and text.

The browser side is OpenAI's Agents SDK (@openai/agents-realtime, its WebRTC transport). This module only
mints the short-lived client key it connects with, so the API key never leaves the server.
"""

from __future__ import annotations

import os
from datetime import timedelta

import httpx

from app.calcom import CalError
from app.config import Settings
from app.scheduling import Scheduler

CLIENT_SECRETS_URL = "https://api.openai.com/v1/realtime/client_secrets"
KEY_SECONDS = 120  # only needed to open the connection; the call itself lasts as long as the page keeps it


class VoiceError(Exception):
    pass


def available() -> bool:
    return bool(os.getenv("OPENAI_API_KEY"))


# What the transcriber should expect, so an unclear word is heard as the likely one ("list my schedule", not
# "Lisa's schedule"). It describes the setting; names go in keywords.
SCENE = (
    "Someone is talking to their calendar assistant. They ask about their schedule, meetings, openings and "
    "contacts, and book, move or cancel meetings with people, naming days and times. Requests are short, often "
    'start with "list", "book", "move" or "cancel", and may be spoken with an accent, in English or Chinese or '
    "a mix of both."
)
MAX_NAMES = 100


def names(sched: Scheduler) -> list[str]:
    """People the user may name, as spelling hints for the transcriber: those on the calendar now, then contacts."""
    now = sched.now()
    try:
        bookings = sched.client.list_bookings(now - timedelta(days=30), now + timedelta(days=30))
    except CalError:
        bookings = []
    met = sorted({a.name for b in bookings for a in b.attendees if a.name})
    everyone = dict.fromkeys(met + [c.name for c in sched.db.list_contacts()])
    # The API refuses the whole session if a keyword has one of these.
    return [n for n in everyone if not set(n) & set("<>\r\n")][:MAX_NAMES]


def session_config(settings: Settings, keywords: list[str]) -> dict:
    # No language is set: the model detects it, short replies like "Confirm" and accented English included.
    transcription: dict = {"model": settings.transcribe_model, "prompt": SCENE}
    if keywords:
        transcription["keywords"] = keywords
    return {
        "type": "realtime",
        "model": settings.voice_model,
        "output_modalities": ["audio"],
        "audio": {
            "input": {
                "transcription": transcription,
                "noise_reduction": {"type": "near_field"},
                # Waits longer when a sentence sounds unfinished ("book a meeting with Ava on, um…").
                # The page decides about replies and interruptions, so neither happens here.
                "turn_detection": {"type": "semantic_vad", "eagerness": settings.voice_eagerness,
                                   "create_response": False, "interrupt_response": False},
            },
            "output": {"voice": settings.voice_name},
        },
    }


def client_key(settings: Settings, sched: Scheduler) -> dict:
    """A short-lived key (ek_...) for this session config, and the same config in the SDK's shape: the SDK
    sends it again once connected, so both have to agree."""
    session = session_config(settings, names(sched))
    try:
        r = httpx.post(CLIENT_SECRETS_URL, headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                       timeout=20, json={"expires_after": {"anchor": "created_at", "seconds": KEY_SECONDS},
                                         "session": session})
    except httpx.HTTPError as e:
        raise VoiceError("Could not reach the voice service.") from e
    if r.is_error:
        raise VoiceError(f"The voice service refused the key ({r.status_code}): {r.text[:300]}")
    key = r.json().get("value", "")
    if not key.startswith("ek_"):
        raise VoiceError("The voice service sent no client key.")
    return {"key": key, "model": session["model"], "config": sdk_config(session)}


def sdk_config(session: dict) -> dict:
    """session_config in the Agents SDK's RealtimeSessionConfig shape (camelCase)."""
    audio_in = session["audio"]["input"]
    turns = audio_in["turn_detection"]
    return {
        "outputModalities": session["output_modalities"],
        "audio": {
            "input": {
                "transcription": audio_in["transcription"],
                "noiseReduction": audio_in["noise_reduction"],
                "turnDetection": {"type": turns["type"], "eagerness": turns["eagerness"],
                                  "createResponse": turns["create_response"],
                                  "interruptResponse": turns["interrupt_response"]},
            },
            "output": {"voice": session["audio"]["output"]["voice"]},
        },
    }
