import socket
import struct
import time


BIND_IP = "0.0.0.0"
BIND_PORT = 5001

# Unityから送るPCMパケットの独自ヘッダ
#
# !       : ネットワークバイトオーダー（big endian）
# 4s      : 識別子 PCM1
# I       : stream_id
# I       : sequence
# I       : total_frames
# I       : sample_rate
# H       : channels
# H       : bits_per_sample
# I       : sample_count
#
# 合計28 bytes
HEADER_FORMAT = "!4sIIIIHHI"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)


def main() -> None:
    udp_socket = socket.socket(
        socket.AF_INET,
        socket.SOCK_DGRAM,
    )

    udp_socket.bind(
        (BIND_IP, BIND_PORT)
    )

    print(
        f"PCM UDP受信待機中: "
        f"{BIND_IP}:{BIND_PORT}",
        flush=True,
    )

    print(
        f"ヘッダサイズ: "
        f"{HEADER_SIZE} bytes",
        flush=True,
    )

    current_stream_id = None
    expected_total_frames = None

    received_frames = {}
    duplicate_count = 0
    order_warning_count = 0

    last_sequence = None
    last_receive_time_ns = None
    first_receive_time_ns = None

    try:
        while True:
            packet, sender = udp_socket.recvfrom(
                65535
            )

            receive_time_ns = time.monotonic_ns()

            if len(packet) < HEADER_SIZE:
                print(
                    f"短すぎるパケットを受信: "
                    f"{len(packet)} bytes, "
                    f"sender={sender}",
                    flush=True,
                )
                continue

            try:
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
                    HEADER_FORMAT,
                    packet[:HEADER_SIZE],
                )
            except struct.error as error:
                print(
                    f"ヘッダ解析失敗: {error}",
                    flush=True,
                )
                continue

            if magic != b"PCM1":
                print(
                    f"PCM1ではないパケットを受信: "
                    f"magic={magic!r}",
                    flush=True,
                )
                continue

            if total_frames == 0:
                print(
                    "total_framesが0なので無視します",
                    flush=True,
                )
                continue

            if sequence >= total_frames:
                print(
                    f"sequenceが範囲外です: "
                    f"sequence={sequence}, "
                    f"total={total_frames}",
                    flush=True,
                )
                continue

            if channels == 0:
                print(
                    "channelsが0なので無視します",
                    flush=True,
                )
                continue

            if (
                bits_per_sample == 0
                or bits_per_sample % 8 != 0
            ):
                print(
                    f"bits_per_sampleが不正です: "
                    f"{bits_per_sample}",
                    flush=True,
                )
                continue

            pcm_data = packet[HEADER_SIZE:]

            bytes_per_sample = (
                channels
                * (bits_per_sample // 8)
            )

            expected_pcm_bytes = (
                sample_count
                * bytes_per_sample
            )

            if len(pcm_data) != expected_pcm_bytes:
                print(
                    f"PCMサイズ不一致: "
                    f"sequence={sequence}, "
                    f"actual={len(pcm_data)}, "
                    f"expected={expected_pcm_bytes}",
                    flush=True,
                )
                continue

            # 新しい音声送信が始まった場合
            if current_stream_id != stream_id:
                current_stream_id = stream_id
                expected_total_frames = total_frames

                received_frames = {}
                duplicate_count = 0
                order_warning_count = 0

                last_sequence = None
                last_receive_time_ns = None
                first_receive_time_ns = receive_time_ns

                print(
                    "",
                    flush=True,
                )

                print(
                    f"PCM受信開始: "
                    f"stream_id={stream_id}, "
                    f"total_frames={total_frames}, "
                    f"sample_rate={sample_rate}, "
                    f"channels={channels}, "
                    f"bits={bits_per_sample}, "
                    f"sender={sender}",
                    flush=True,
                )

            if total_frames != expected_total_frames:
                print(
                    f"total_framesが途中で変化しました: "
                    f"first={expected_total_frames}, "
                    f"current={total_frames}",
                    flush=True,
                )
                continue

            if sequence in received_frames:
                duplicate_count += 1

                print(
                    f"重複Frame: "
                    f"sequence={sequence}",
                    flush=True,
                )

                continue

            if (
                last_sequence is not None
                and sequence != last_sequence + 1
            ):
                order_warning_count += 1

                print(
                    f"到着順の不連続: "
                    f"previous={last_sequence}, "
                    f"current={sequence}",
                    flush=True,
                )

            if last_receive_time_ns is None:
                arrival_gap_ms = None
            else:
                arrival_gap_ms = (
                    receive_time_ns
                    - last_receive_time_ns
                ) / 1_000_000

            received_frames[sequence] = pcm_data
            last_sequence = sequence
            last_receive_time_ns = receive_time_ns

            if arrival_gap_ms is None:
                gap_text = "---"
            else:
                gap_text = (
                    f"{arrival_gap_ms:.3f} ms"
                )

            print(
                f"受信: "
                f"stream={stream_id}, "
                f"sequence={sequence}"
                f"/{total_frames - 1}, "
                f"samples={sample_count}, "
                f"pcm={len(pcm_data)} bytes, "
                f"gap={gap_text}, "
                f"received="
                f"{len(received_frames)}"
                f"/{total_frames}",
                flush=True,
            )

            # 全Frameを受信した場合
            if len(received_frames) == total_frames:
                finish_time_ns = receive_time_ns

                elapsed_ms = (
                    finish_time_ns
                    - first_receive_time_ns
                ) / 1_000_000

                missing_sequences = [
                    number
                    for number in range(
                        total_frames
                    )
                    if number
                    not in received_frames
                ]

                total_pcm_bytes = sum(
                    len(received_frames[number])
                    for number in sorted(
                        received_frames
                    )
                )

                print(
                    "",
                    flush=True,
                )

                print(
                    "PCM全Frame受信完了",
                    flush=True,
                )

                print(
                    f"stream_id="
                    f"{stream_id}",
                    flush=True,
                )

                print(
                    f"受信Frame数="
                    f"{len(received_frames)}"
                    f"/{total_frames}",
                    flush=True,
                )

                print(
                    f"PCM合計="
                    f"{total_pcm_bytes} bytes",
                    flush=True,
                )

                print(
                    f"受信時間="
                    f"{elapsed_ms:.3f} ms",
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

    except KeyboardInterrupt:
        print(
            "\nPCM UDP受信を終了します",
            flush=True,
        )

        if expected_total_frames is not None:
            missing_sequences = [
                number
                for number in range(
                    expected_total_frames
                )
                if number not in received_frames
            ]

            print(
                f"受信済み="
                f"{len(received_frames)}"
                f"/{expected_total_frames}",
                flush=True,
            )

            print(
                f"欠損sequence="
                f"{missing_sequences}",
                flush=True,
            )

    finally:
        udp_socket.close()


if __name__ == "__main__":
    main()
