import asyncio
import json
import time

import moq


RELAY_URL = "https://10.200.1.1:4443"
BROADCAST_NAME = "experiment/audio-priority/unity"
AUDIO_TRACK_NAME = "audio"


async def main() -> None:
    moq.log_level("info")
    print(f"Relayへ接続します: {RELAY_URL}", flush=True)

    async with moq.Client(RELAY_URL, tls_verify=False) as client:
        print(
            f"Broadcast待機中: {BROADCAST_NAME}",
            flush=True,
        )

        broadcast = await client.announced_broadcast(
            BROADCAST_NAME
        )

        audio_track = await broadcast.subscribe_track(
            AUDIO_TRACK_NAME,
            moq.Subscription(priority=255),
        )

        print("Audio Track受信待機中...", flush=True)

        try:
            async for group in audio_track:
                async for frame in group:
                    receive_time_ns = time.monotonic_ns()
                    payload = frame.payload

                    if len(payload) < 12:
                        print(
                            f"短すぎるFrameを受信: "
                            f"{len(payload)} bytes",
                            flush=True,
                        )
                        continue

                    sequence = int.from_bytes(
                        payload[0:4],
                        byteorder="big",
                    )

                    send_time_ns = int.from_bytes(
                        payload[4:12],
                        byteorder="big",
                    )

                    delay_ms = (
                        receive_time_ns - send_time_ns
                    ) / 1_000_000

                    unity_data = payload[12:]

                    try:
                        message = json.loads(
                            unity_data.decode("utf-8")
                        )
                    except (
                        UnicodeDecodeError,
                        json.JSONDecodeError,
                    ):
                        message = None

                    print(
                        f"Audio受信: "
                        f"sequence={sequence}, "
                        f"size={len(payload)} bytes, "
                        f"delay={delay_ms:.3f} ms, "
                        f"Unity JSON={message}",
                        flush=True,
                    )

        finally:
            audio_track.cancel()


asyncio.run(main())
