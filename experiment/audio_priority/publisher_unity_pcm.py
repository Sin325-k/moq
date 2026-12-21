import asyncio
import socket
import struct
import time

import moq


# MoQの接続設定
RELAY_URL = "https://10.200.1.1:4443"
BROADCAST_NAME = "experiment/audio-priority/unity-pcm"
AUDIO_TRACK_NAME = "audio"

# UnityからPCMを受信するUDP設定
UDP_BIND_IP = "192.168.12.196"
UDP_BIND_PORT = 5001

# Unity側で付けたヘッダ
#
# 4s : magic            PCM1
# I  : stream_id
# I  : sequence
# I  : total_frames
# I  : sample_rate
# H  : channels
# H  : bits_per_sample
# I  : sample_count
PCM_HEADER_FORMAT = "!4sIIIIHHI"
PCM_HEADER_SIZE = struct.calcsize(PCM_HEADER_FORMAT)


def parse_pcm_packet(data: bytes):
    """Unityから届いたPCMパケットを解析する。"""

    if len(data) < PCM_HEADER_SIZE:
        raise ValueError(
            f"パケットが短すぎます: "
            f"{len(data)} bytes"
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

    if bits_per_sample <= 0:
        raise ValueError(
            f"bits_per_sampleが不正です: "
            f"{bits_per_sample}"
        )

    if bits_per_sample % 8 != 0:
        raise ValueError(
            f"bits_per_sampleが8の倍数ではありません: "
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
        "pcm_bytes": len(pcm_payload),
    }


async def main() -> None:
    loop = asyncio.get_running_loop()

    # UnityからのUDPを受信するソケット
    udp_socket = socket.socket(
        socket.AF_INET,
        socket.SOCK_DGRAM,
    )

    udp_socket.setblocking(False)

    udp_socket.bind(
        (UDP_BIND_IP, UDP_BIND_PORT)
    )

    moq.log_level("info")

    print(
        f"Relayへ接続します: {RELAY_URL}",
        flush=True,
    )

    print(
        f"PCMヘッダサイズ: "
        f"{PCM_HEADER_SIZE} bytes",
        flush=True,
    )

    previous_stream_id = None
    previous_sequence = None
    previous_receive_time_ns = None

    try:
        async with moq.Client(
            RELAY_URL,
            tls_verify=False,
        ) as client:
            # Broadcastを公開
            broadcast = client.create_broadcast(
                BROADCAST_NAME
            )

            # Audio Trackを公開
            audio_track = broadcast.publish_track(
                AUDIO_TRACK_NAME
            )

            broadcast.announce()

            print(
                f"Broadcast公開: "
                f"{BROADCAST_NAME}",
                flush=True,
            )

            print(
                f"UnityからのPCM UDP受信待機中: "
                f"{UDP_BIND_IP}:{UDP_BIND_PORT}",
                flush=True,
            )

            try:
                while True:
                    data, sender = (
                        await loop.sock_recvfrom(
                            udp_socket,
                            65535,
                        )
                    )

                    receive_time_ns = (
                        time.monotonic_ns()
                    )

                    try:
                        information = (
                            parse_pcm_packet(data)
                        )
                    except ValueError as error:
                        print(
                            f"PCMパケットを解析できません: "
                            f"{error}, sender={sender}",
                            flush=True,
                        )
                        continue

                    stream_id = information[
                        "stream_id"
                    ]

                    sequence = information[
                        "sequence"
                    ]

                    # 新しい音声ストリームを受信
                    if stream_id != previous_stream_id:
                        print(
                            f"新しいPCM Streamを受信: "
                            f"stream_id={stream_id}, "
                            f"total_frames="
                            f"{information['total_frames']}, "
                            f"sample_rate="
                            f"{information['sample_rate']}, "
                            f"channels="
                            f"{information['channels']}, "
                            f"bits="
                            f"{information['bits_per_sample']}",
                            flush=True,
                        )

                        previous_stream_id = stream_id
                        previous_sequence = None
                        previous_receive_time_ns = None

                    # UDP到着順の確認
                    if (
                        previous_sequence is not None
                        and sequence
                        != previous_sequence + 1
                    ):
                        print(
                            f"UDP sequence警告: "
                            f"previous={previous_sequence}, "
                            f"current={sequence}",
                            flush=True,
                        )

                    # UDPの受信間隔
                    if previous_receive_time_ns is None:
                        receive_gap_ms = None
                    else:
                        receive_gap_ms = (
                            receive_time_ns
                            - previous_receive_time_ns
                        ) / 1_000_000

                    # UDPパケット全体をMoQへ格納
                    #
                    # 1個の20 ms PCMパケット
                    #     ↓
                    # 1個のMoQ Group
                    #     ↓
                    # 1個のMoQ Frame
                    audio_group = (
                        audio_track.append_group()
                    )

                    audio_group.write_frame(
                        data,
                        timestamp_us=(
                            sequence *
                            20_000
                        ),
                    )

                    audio_group.finish()

                    if receive_gap_ms is None:
                        gap_text = "-"
                    else:
                        gap_text = (
                            f"{receive_gap_ms:.3f} ms"
                        )

                    print(
                        f"MoQ Audio Trackへ格納: "
                        f"stream={stream_id}, "
                        f"sequence={sequence}/"
                        f"{information['total_frames'] - 1}, "
                        f"samples="
                        f"{information['sample_count']}, "
                        f"PCM="
                        f"{information['pcm_bytes']} bytes, "
                        f"UDP gap={gap_text}",
                        flush=True,
                    )

                    previous_sequence = sequence
                    previous_receive_time_ns = (
                        receive_time_ns
                    )

            finally:
                audio_track.finish()
                broadcast.finish()

    finally:
        udp_socket.close()


if __name__ == "__main__":
    asyncio.run(main())
