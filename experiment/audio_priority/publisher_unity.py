import asyncio
import json
import socket
import struct
import time

import moq


RELAY_URL = "https://localhost:4443"
BROADCAST_NAME = "experiment/audio-priority/unity"
AUDIO_TRACK_NAME = "audio"

UDP_BIND_IP = "192.168.12.196"
UDP_BIND_PORT = 5001

WAV_MAGIC = b"WAV1"
WAV_HEADER_SIZE = 12


async def main() -> None:
    loop = asyncio.get_running_loop()

    udp_socket = socket.socket(
        socket.AF_INET,
        socket.SOCK_DGRAM,
    )
    udp_socket.setblocking(False)
    udp_socket.bind((UDP_BIND_IP, UDP_BIND_PORT))

    moq.log_level("debug")
    print(f"Relayへ接続します: {RELAY_URL}", flush=True)

    try:
        async with moq.Client(
            RELAY_URL,
            tls_verify=False,
        ) as client:
            broadcast = client.create_broadcast(
                BROADCAST_NAME
            )
            audio_track = broadcast.publish_track(
                AUDIO_TRACK_NAME
            )

            print(
                f"UnityからのUDP受信待機中: "
                f"{UDP_BIND_IP}:{UDP_BIND_PORT}",
                flush=True,
            )

            try:
                while True:
                    data, addr = await loop.sock_recvfrom(
                        udp_socket,
                        65535,
                    )

                    # WAVデータかJSONかを先頭4 bytesで判定
                    if data.startswith(WAV_MAGIC):
                        if len(data) < WAV_HEADER_SIZE:
                            print(
                                "WAVパケットが短すぎます",
                                flush=True,
                            )
                            continue

                        try:
                            (
                                magic,
                                sequence,
                                total_chunks,
                            ) = struct.unpack(
                                "!4sII",
                                data[:WAV_HEADER_SIZE],
                            )
                        except struct.error as error:
                            print(
                                f"WAVヘッダ解析失敗: {error}",
                                flush=True,
                            )
                            continue

                        wav_chunk = data[WAV_HEADER_SIZE:]

                        if sequence >= total_chunks:
                            print(
                                f"不正なsequence: "
                                f"{sequence}/{total_chunks}",
                                flush=True,
                            )
                            continue

                        send_time_ns = time.monotonic_ns()

                        # MoQ Frame内の構造
                        # 0～3 bytes：WAV1
                        # 4～7 bytes：sequence
                        # 8～11 bytes：全分割数
                        # 12～19 bytes：MoQ格納時刻
                        # 20 bytes以降：WAV分割データ
                        payload = (
                            WAV_MAGIC
                            + sequence.to_bytes(
                                4,
                                byteorder="big",
                            )
                            + total_chunks.to_bytes(
                                4,
                                byteorder="big",
                            )
                            + send_time_ns.to_bytes(
                                8,
                                byteorder="big",
                            )
                            + wav_chunk
                        )

                        audio_group = (
                            audio_track.append_group()
                        )
                        audio_group.write_frame(
                            payload,
                            timestamp_us=sequence * 5_000,
                        )
                        audio_group.finish()

                        print(
                            f"WAVをMoQ Audio Trackへ格納: "
                            f"sequence={sequence}/"
                            f"{total_chunks - 1}, "
                            f"wav={len(wav_chunk)} bytes, "
                            f"sender={addr}",
                            flush=True,
                        )

                        continue

                    # WAV1でなければ従来のJSONとして処理
                    try:
                        message = json.loads(
                            data.decode("utf-8")
                        )
                        track_name = message["track"]
                        sequence = int(
                            message["sequence"]
                        )
                    except (
                        UnicodeDecodeError,
                        json.JSONDecodeError,
                        KeyError,
                        TypeError,
                        ValueError,
                    ) as error:
                        print(
                            f"受信データを解析できません: "
                            f"{error}",
                            flush=True,
                        )
                        continue

                    print(
                        f"UnityからJSON受信: "
                        f"track={track_name}, "
                        f"sequence={sequence}, "
                        f"sender={addr}",
                        flush=True,
                    )

                    if track_name != AUDIO_TRACK_NAME:
                        print(
                            f"未対応のTrackなので無視します: "
                            f"{track_name}",
                            flush=True,
                        )
                        continue

                    send_time_ns = time.monotonic_ns()

                    payload = (
                        sequence.to_bytes(
                            4,
                            byteorder="big",
                        )
                        + send_time_ns.to_bytes(
                            8,
                            byteorder="big",
                        )
                        + data
                    )

                    audio_group = audio_track.append_group()
                    audio_group.write_frame(
                        payload,
                        timestamp_us=sequence * 20_000,
                    )
                    audio_group.finish()

                    print(
                        f"JSONをMoQ Audio Trackへ格納: "
                        f"sequence={sequence}",
                        flush=True,
                    )

            finally:
                audio_track.finish()
                broadcast.finish()

    finally:
        udp_socket.close()


asyncio.run(main())
