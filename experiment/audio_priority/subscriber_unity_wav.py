import asyncio
import time
from pathlib import Path

import moq


RELAY_URL = "https://10.200.1.1:4443"
BROADCAST_NAME = "experiment/audio-priority/unity"
AUDIO_TRACK_NAME = "audio"

WAV_MAGIC = b"WAV1"
WAV_HEADER_SIZE = 20

OUTPUT_FILE = Path(__file__).with_name(
    "received_moq.wav"
)


async def main() -> None:
    moq.log_level("info")
    print(f"Relayへ接続します: {RELAY_URL}", flush=True)

    chunks = {}
    expected_total = None

    async with moq.Client(
        RELAY_URL,
        tls_verify=False,
    ) as client:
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

        print("WAV Audio Track受信待機中...", flush=True)

        try:
            async for group in audio_track:
                async for frame in group:
                    receive_time_ns = time.monotonic_ns()
                    payload = frame.payload

                    if len(payload) < WAV_HEADER_SIZE:
                        print(
                            f"短すぎるFrameを無視: "
                            f"{len(payload)} bytes",
                            flush=True,
                        )
                        continue

                    magic = payload[0:4]

                    if magic != WAV_MAGIC:
                        print(
                            f"WAV以外のFrameを無視: "
                            f"magic={magic}",
                            flush=True,
                        )
                        continue

                    sequence = int.from_bytes(
                        payload[4:8],
                        byteorder="big",
                    )

                    total_chunks = int.from_bytes(
                        payload[8:12],
                        byteorder="big",
                    )

                    send_time_ns = int.from_bytes(
                        payload[12:20],
                        byteorder="big",
                    )

                    wav_chunk = payload[20:]

                    if expected_total is None:
                        expected_total = total_chunks
                        print(
                            f"WAV受信開始: "
                            f"total={expected_total}",
                            flush=True,
                        )

                    if total_chunks != expected_total:
                        print(
                            f"全分割数が一致しません: "
                            f"{total_chunks} != "
                            f"{expected_total}",
                            flush=True,
                        )
                        continue

                    if sequence >= expected_total:
                        print(
                            f"不正なsequenceを無視: "
                            f"{sequence}",
                            flush=True,
                        )
                        continue

                    if sequence in chunks:
                        print(
                            f"重複Frameを無視: "
                            f"sequence={sequence}",
                            flush=True,
                        )
                        continue

                    chunks[sequence] = wav_chunk

                    delay_ms = (
                        receive_time_ns - send_time_ns
                    ) / 1_000_000

                    print(
                        f"WAV受信: "
                        f"sequence={sequence}/"
                        f"{expected_total - 1}, "
                        f"wav={len(wav_chunk)} bytes, "
                        f"delay={delay_ms:.3f} ms, "
                        f"received={len(chunks)}/"
                        f"{expected_total}",
                        flush=True,
                    )

                    if len(chunks) != expected_total:
                        continue

                    missing = [
                        number
                        for number in range(expected_total)
                        if number not in chunks
                    ]

                    if missing:
                        print(
                            f"不足sequence: {missing}",
                            flush=True,
                        )
                        continue

                    wav_data = b"".join(
                        chunks[number]
                        for number in range(
                            expected_total
                        )
                    )

                    OUTPUT_FILE.write_bytes(wav_data)

                    print(
                        f"MoQ経由のWAV復元成功: "
                        f"{OUTPUT_FILE}, "
                        f"{len(wav_data)} bytes",
                        flush=True,
                    )

                    audio_track.cancel()
                    return

        finally:
            audio_track.cancel()


asyncio.run(main())
