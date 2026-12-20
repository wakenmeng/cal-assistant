"""Live voice over the OpenAI Realtime API.

One WebRTC connection between the browser and OpenAI does the audio work: it hears the user, decides when
they have finished a thought (semantic turn detection), transcribes, and reads replies aloud. It never
answers on its own (`create_response: False`): every reply comes from the LangGraph agent, so the calendar
rules and confirm cards are the same for voice and text.
"""

from __future__ import annotations

import json
import os
from datetime import timedelta

import httpx

from app.calcom import CalError
from app.config import Settings
from app.scheduling import Scheduler

CALLS_URL = "https://api.openai.com/v1/realtime/calls"


class VoiceError(Exception):
    pass


def available() -> bool:
    return bool(os.getenv("OPENAI_API_KEY"))


def names(sched: Scheduler) -> list[str]:
    """People on the calendar, as spelling hints for the transcriber."""
    now = sched.now()
    try:
        bookings = sched.client.list_bookings(now - timedelta(days=30), now + timedelta(days=30))
    except CalError:
        return []
    return sorted({a.name for b in bookings for a in b.attendees if a.name})[:50]


def session_config(settings: Settings, keywords: list[str]) -> dict:
    # No language is set: the model detects it, short replies like "Confirm" and accented English included.
    transcription: dict = {"model": settings.transcribe_model}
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


def connect(settings: Settings, sched: Scheduler, sdp_offer: str) -> str:
    """Trade the browser's SDP offer for OpenAI's answer. The API key never leaves the server."""
    session = session_config(settings, names(sched))
    try:
        r = httpx.post(CALLS_URL, headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}, timeout=20,
                       files={"sdp": (None, sdp_offer, "application/sdp"),
                              "session": (None, json.dumps(session), "application/json")})
    except httpx.HTTPError as e:
        raise VoiceError("Could not reach the voice service.") from e
    if r.is_error:
        raise VoiceError(f"The voice service refused the connection ({r.status_code}): {r.text[:300]}")
    return r.text
