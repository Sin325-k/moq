import asyncio
import struct
import time

import moq


# Subscriberから見たRelayのアドレス
RELAY_URL = "https://10.200.1.1:4443"

# Publisher側と同じ名前にする
BROADCAST_NAME = "experiment/audio-priority/unity-pcm"
AUDIO_TRACK_NAME = "audio"

# Unity側で付けた28 bytesのヘッダ
PCM_HEADER_FORMAT = "!4sIIIIHHI"
PCM_HEADER_SIZE = struct.calcsize(PCM_HEADER_FORMAT)


def parse_pcm_packet(data: bytes):
    """MoQ Frameに入っているPCMパケットを解析する。"""

    if len(data) < PCM_HEADER_SIZE:
        raise ValueError(
            f"Frameが短すぎます: {len(data)} bytes"
        )

    (
        magic,
        stream_id,
        sequence,
        total_frames,
        sample_rate,
        channels,
        bits_per_sample,
        sample_count,
    ) = struct.unpack(
        PCM_HEADER_FORMAT,
        data[:PCM_HEADER_SIZE],
    )

    if magic != b"PCM1":
        raise ValueError(
            f"識別子がPCM1ではありません: {magic!r}"
        )

    if total_frames <= 0:
        raise ValueError(
            f"total_framesが不正です: {total_frames}"
        )

    if sequence >= total_frames:
        raise ValueError(
            f"sequenceが範囲外です: "
            f"{sequence}/{total_frames}"
        )

    if sample_rate <= 0:
        raise ValueError(
            f"sample_rateが不正です: {sample_rate}"
        )

    if channels <= 0:
        raise ValueError(
            f"channelsが不正です: {channels}"
        )

    if (
        bits_per_sample <= 0
        or bits_per_sample % 8 != 0
    ):
        raise ValueError(
            f"bits_per_sampleが不正です: "
            f"{bits_per_sample}"
        )

    bytes_per_sample = (
        channels *
        (bits_per_sample // 8)
    )

    expected_pcm_bytes = (
        sample_count *
        bytes_per_sample
    )

    pcm_payload = data[PCM_HEADER_SIZE:]

    if len(pcm_payload) != expected_pcm_bytes:
        raise ValueError(
            f"PCMサイズが一致しません: "
            f"actual={len(pcm_payload)}, "
            f"expected={expected_pcm_bytes}"
        )

    return {
        "stream_id": stream_id,
        "sequence": sequence,
        "total_frames": total_frames,
        "sample_rate": sample_rate,
        "channels": channels,
        "bits_per_sample": bits_per_sample,
        "sample_count": sample_count,
        "pcm_payload": pcm_payload,
    }


async def main() -> None:
    moq.log_level("info")

    print(
        f"Relayへ接続します: {RELAY_URL}",
        flush=True,
    )

    async with moq.Client(
        RELAY_URL,
        tls_verify=False,
    ) as client:
        print(
            f"Broadcast待機中: "
            f"{BROADCAST_NAME}",
            flush=True,
        )

        broadcast = await client.announced_broadcast(
            BROADCAST_NAME
        )

        print(
            "Broadcastを検出しました",
            flush=True,
        )

        audio_track = await broadcast.subscribe_track(
            AUDIO_TRACK_NAME,
            moq.Subscription(priority=255),
        )

        print(
            "PCM Audio Track受信待機中...",
            flush=True,
        )

        current_stream_id = None
        total_frames = None
        received_sequences = set()

        pcm_total_bytes = 0
        duplicate_count = 0
        order_warning_count = 0
        previous_sequence = None

        first_receive_time_ns = None
        last_receive_time_ns = None

        try:
            async for group in audio_track:
                async for frame in group:
                    receive_time_ns = time.monotonic_ns()

                    # MoQ Frameから送信時のUDPパケットを取得
                    data = bytes(frame.payload)

                    try:
                        information = parse_pcm_packet(
                            data
                        )
                    except ValueError as error:
                        print(
                            f"PCM Frame解析失敗: {error}",
                            flush=True,
                        )
                        continue

                    stream_id = information[
                        "stream_id"
                    ]

                    sequence = information[
                        "sequence"
                    ]

                    # 新しい音声送信を検出
                    if stream_id != current_stream_id:
                        current_stream_id = stream_id
                        total_frames = information[
                            "total_frames"
                        ]

                        received_sequences = set()
                        pcm_total_bytes = 0
                        duplicate_count = 0
                        order_warning_count = 0
                        previous_sequence = None

                        first_receive_time_ns = (
                            receive_time_ns
                        )

                        last_receive_time_ns = (
                            receive_time_ns
                        )

                        print(
                            "",
                            flush=True,
                        )

                        print(
                            "新しいPCM Streamを受信",
                            flush=True,
                        )

                        print(
                            f"stream_id={stream_id}",
                            flush=True,
                        )

                        print(
                            f"音声形式="
                            f"{information['sample_rate']} Hz, "
                            f"{information['channels']} ch, "
                            f"{information['bits_per_sample']} bit",
                            flush=True,
                        )

                        print(
                            f"total_frames={total_frames}",
                            flush=True,
                        )

                    # 同一Stream内で形式が変わっていないか確認
                    if (
                        information["total_frames"]
                        != total_frames
                    ):
                        print(
                            f"total_frames警告: "
                            f"expected={total_frames}, "
                            f"actual="
                            f"{information['total_frames']}",
                            flush=True,
                        )
                        continue

                    # 到着順の確認
                    if (
                        previous_sequence is not None
                        and sequence
                        != previous_sequence + 1
                    ):
                        order_warning_count += 1

                        print(
                            f"到着順警告: "
                            f"previous={previous_sequence}, "
                            f"current={sequence}",
                            flush=True,
                        )

                    # 重複確認
                    if sequence in received_sequences:
                        duplicate_count += 1

                        print(
                            f"重複Frame: "
                            f"sequence={sequence}",
                            flush=True,
                        )
                    else:
                        received_sequences.add(sequence)

                        pcm_total_bytes += len(
                            information["pcm_payload"]
                        )

                    last_receive_time_ns = receive_time_ns
                    previous_sequence = sequence

                    print(
                        f"PCM受信: "
                        f"sequence={sequence}/"
                        f"{total_frames - 1}, "
                        f"samples="
                        f"{information['sample_count']}, "
                        f"PCM="
                        f"{len(information['pcm_payload'])} bytes, "
                        f"received="
                        f"{len(received_sequences)}/"
                        f"{total_frames}",
                        flush=True,
                    )

                    # 全Frameを受信したら結果を表示
                    if (
                        len(received_sequences)
                        == total_frames
                    ):
                        receive_duration_ms = (
                            last_receive_time_ns
                            - first_receive_time_ns
                        ) / 1_000_000

                        missing_sequences = [
                            number
                            for number in range(
                                total_frames
                            )
                            if number
                            not in received_sequences
                        ]

                        print(
                            "",
                            flush=True,
                        )

                        print(
                            "MoQ PCM全Frame受信完了",
                            flush=True,
                        )

                        print(
                            f"stream_id="
                            f"{current_stream_id}",
                            flush=True,
                        )

                        print(
                            f"受信Frame数="
                            f"{len(received_sequences)}/"
                            f"{total_frames}",
                            flush=True,
                        )

                        print(
                            f"PCM合計="
                            f"{pcm_total_bytes} bytes",
                            flush=True,
                        )

                        print(
                            f"受信時間="
                            f"{receive_duration_ms:.3f} ms",
                            flush=True,
                        )

                        print(
                            f"重複数="
                            f"{duplicate_count}",
                            flush=True,
                        )

                        print(
                            f"到着順警告数="
                            f"{order_warning_count}",
                            flush=True,
                        )

                        print(
                            f"欠損sequence="
                            f"{missing_sequences}",
                            flush=True,
                        )

                        print(
                            "次のPCM Streamを待機します",
                            flush=True,
                        )

        finally:
            audio_track.cancel()


if __name__ == "__main__":
    asyncio.run(main())
