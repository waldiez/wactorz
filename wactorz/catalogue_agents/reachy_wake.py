# SPDX-License-Identifier: Apache-2.0
"""Offline keyword spotting on the SDK microphone, owned by one capture worker."""

import time
from threading import Event
from typing import Any

from wactorz.catalogue_agents.reachy_vad import _mono_float32, _pcm16_bytes, drain_audio


class WakeWordError(RuntimeError):
    """The local keyword detector cannot run with the selected input."""

    @classmethod
    def missing(cls) -> "WakeWordError":
        """Return the installation hint for the optional decoder."""
        return cls("Install wactorz[reachy-wake] to enable local wake-word detection.")

    @classmethod
    def unknown(cls, word: str) -> "WakeWordError":
        """Report a word missing from the bundled English dictionary."""
        return cls(f"Unknown wake word {word!r}. Choose a short English phrase.")

    @classmethod
    def input_rate(cls) -> "WakeWordError":
        """Report an incompatible capture backend."""
        return cls("Wake-word detection needs the 16 kHz Reachy microphone.")

    @classmethod
    def no_samples(cls) -> "WakeWordError":
        """Report an open microphone that stopped delivering data."""
        return cls("No microphone samples for five seconds. Check the Reachy media connection.")


class WakeDetector:
    """Spot a configured phrase with the English acoustic model bundled with PocketSphinx."""

    def __init__(self, phrase: str) -> None:
        try:
            from pocketsphinx import Decoder  # pyright: ignore[reportMissingImports]  # optional
        except ImportError as exc:
            raise WakeWordError.missing() from exc
        self.phrase: str = " ".join(phrase.lower().split())
        if not self.phrase or len(self.phrase.split()) > 6:
            raise WakeWordError.unknown(phrase)
        self.decoder: Any = Decoder(lm=None, samprate=16000, loglevel="ERROR")
        if not self.decoder.lookup_word("reachy"):
            self.decoder.add_word("reachy", "R IY CH IY")
        for word in self.phrase.split():
            if not self.decoder.lookup_word(word):
                raise WakeWordError.unknown(word)
        self.decoder.add_keyphrase("wake", self.phrase)
        self.decoder.activate_search("wake")

    def listen(self, media: Any, cancel: Event) -> bool:
        """Return on detection or preemption. Discard buffered playback before arming."""
        if int(media.get_input_audio_samplerate()) != 16000:
            raise WakeWordError.input_rate()
        channels = max(1, int(media.get_input_channels()))
        decoder = self.decoder
        media.start_recording()
        try:
            drain_audio(media, 0.1, cancel)
            decoder.start_utt()
            try:
                last_sample = time.monotonic()
                while not cancel.is_set():
                    sample = media.get_audio_sample()
                    if sample is None or not len(sample):
                        if time.monotonic() - last_sample >= 5:
                            raise WakeWordError.no_samples()
                        cancel.wait(0.01)
                        continue
                    last_sample = time.monotonic()
                    decoder.process_raw(_pcm16_bytes(_mono_float32(sample, channels)), False, False)
                    hypothesis = decoder.hyp()
                    if hypothesis and hypothesis.hypstr.strip() == self.phrase:
                        return True
            finally:
                decoder.end_utt()
        finally:
            media.stop_recording()
        return False
