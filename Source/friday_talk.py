from __future__ import annotations

import argparse
import os
from pathlib import Path

import speech_recognition as sr

from friday_runtime import build_friday_agent
from friday_stt import PushToTalkSTT, list_input_devices
from friday_tts import PiperConfig, PiperTTS


def handle_turn(agent, tts: PiperTTS, user_input: str, speak: bool = True) -> None:
    response = agent.handle(user_input)
    print(f"Route: {response.decision.route.value}")
    print(f"Reason: {response.decision.reason}")
    if response.decision.canonical_text and response.decision.canonical_text != user_input:
        print(f"Understood as: {response.decision.canonical_text}")
    print(f"FRIDAY: {response.message}")

    if speak:
        tts_status = tts.speak(response.message)
        if tts_status != "Spoken.":
            print(f"TTS: {tts_status}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run FRIDAY with Piper text-to-speech.")
    parser.add_argument(
        "--live-local",
        action="store_true",
        help="Allow local commands like 'open <app>' to launch apps.",
    )
    parser.add_argument(
        "--no-voice",
        action="store_true",
        help="Print responses without speaking them.",
    )
    parser.add_argument(
        "--voice-dir",
        default=None,
        help="Folder containing piper.exe and Amy voice files.",
    )
    parser.add_argument(
        "--piper-exe",
        help="Explicit path to piper.exe.",
    )
    parser.add_argument(
        "--voice-model",
        help="Explicit path to the Piper .onnx voice model.",
    )
    parser.add_argument(
        "--voice-config",
        help="Explicit path to the Piper voice .json config.",
    )
    parser.add_argument(
        "--tts-status",
        action="store_true",
        help="Print Piper readiness and exit.",
    )
    parser.add_argument(
        "--say",
        help="Speak one phrase through Piper and exit.",
    )
    parser.add_argument(
        "--push-to-talk",
        action="store_true",
        help="Use local microphone speech input. Press Enter to start and Enter to stop each turn.",
    )
    parser.add_argument(
        "--listen",
        action="store_true",
        help="Use hands-free microphone listening. FRIDAY listens for a phrase, answers, then listens again.",
    )
    parser.add_argument(
        "--wake-word",
        default=os.getenv("FRIDAY_WAKE_WORD", ""),
        help="Optional wake word for hands-free listening. FRIDAY will only respond after hearing this word.",
    )
    parser.add_argument(
        "--stt-status",
        action="store_true",
        help="Print local speech input readiness and exit.",
    )
    parser.add_argument(
        "--list-input-devices",
        action="store_true",
        help="List microphone input devices and exit.",
    )
    args = parser.parse_args()

    agent = build_friday_agent(dry_run=not args.live_local)
    tts_config = None
    if bool(args.piper_exe) != bool(args.voice_model):
        parser.error("--piper-exe and --voice-model must be supplied together.")

    if args.piper_exe and args.voice_model:
        tts_config = PiperConfig(
            executable=Path(args.piper_exe),
            model=Path(args.voice_model),
            config=Path(args.voice_config) if args.voice_config else None,
        )

    tts = PiperTTS(config=tts_config, voice_dir=args.voice_dir)
    stt = PushToTalkSTT()

    if args.tts_status:
        print(tts.status())
        return

    if args.stt_status:
        print(stt.status())
        return

    if args.list_input_devices:
        print(list_input_devices())
        return

    if args.say:
        print(tts.speak(args.say))
        return

    print("FRIDAY talk mode is running. Type 'exit' to quit.")
    print("Local actions:", "live" if args.live_local else "dry-run")
    if not args.no_voice:
        print("Voice:", tts.status())
    if args.push_to_talk:
        print("Speech:", stt.status())
        print("Push-to-talk: press Enter to start recording, then Enter again to stop.")
    if args.listen:
        print("Speech:", stt.status())
        print("Hands-free listening: speak after 'Listening...'. Say 'exit' or 'quit' to stop.")

    while True:
        if args.listen:
            try:
                print("Listening...")
                user_input = stt.listen_for_phrase().strip()
            except sr.WaitTimeoutError:
                print("I did not catch any speech.")
                continue
            except Exception as error:
                print(f"Speech input error: {error}")
                continue
                if not user_input:
                    print("I did not catch any speech.")
                    continue

                if args.wake_word:
                    normalized_input = user_input.lower()
                    wake_word = args.wake_word.lower().strip()
                    if wake_word not in normalized_input:
                        print(f"Waiting for wake word '{args.wake_word}'.")
                        continue

                    cleaned = normalized_input.replace(wake_word, "", 1).strip()
                    if not cleaned:
                        print(f"Wake word '{args.wake_word}' heard. Please say your command.")
                        continue
                    user_input = cleaned

                print(f"You: {user_input}")
        else:
            user_input = input("You: ").strip()

        if user_input.lower() in {"exit", "quit"}:
            print("FRIDAY: Goodbye.")
            if not args.no_voice:
                tts.speak("Goodbye.")
            return

        handle_turn(agent, tts, user_input, speak=not args.no_voice)


if __name__ == "__main__":
    main()
