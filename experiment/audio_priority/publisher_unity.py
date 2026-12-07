import asyncio
import json
import socket
import time

import moq


RELAY_URL = "https://localhost:4443"
BROADCAST_NAME = "experiment/audio-priority/unity"
AUDIO_TRACK_NAME = "audio"

UDP_BIND_IP = "192.168.12.196"
UDP_BIND_PORT = 5001


async def main() -> None:
    loop = asyncio.get_running_loop()

    # UnityからのUDPを受信するソケット
    udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp_socket.setblocking(False)
    udp_socket.bind((UDP_BIND_IP, UDP_BIND_PORT))

    moq.log_level("debug")
    print(f"Relayへ接続します: {RELAY_URL}", flush=True)

    try:
        async with moq.Client(RELAY_URL, tls_verify=False) as client:
            # MoQのBroadcastとAudio Trackを作成
            broadcast = client.create_broadcast(BROADCAST_NAME)
            audio_track = broadcast.publish_track(AUDIO_TRACK_NAME)

            print(
                f"UnityからのUDP受信待機中: "
                f"{UDP_BIND_IP}:{UDP_BIND_PORT}",
                flush=True,
            )

            try:
                while True:
                    # UnityからUDPデータを受信
                    data, addr = await loop.sock_recvfrom(
                        udp_socket,
                        65535,
                    )

                    try:
                        # バイト列をJSONへ戻す
                        message = json.loads(data.decode("utf-8"))
                        track_name = message["track"]
                        sequence = int(message["sequence"])
                    except (
                        UnicodeDecodeError,
                        json.JSONDecodeError,
                        KeyError,
                        TypeError,
                        ValueError,
                    ) as error:
                        print(
                            f"受信データを解析できません: {error}",
                            flush=True,
                        )
                        continue

                    print(
                        f"Unityから受信: "
                        f"track={track_name}, "
                        f"sequence={sequence}, "
                        f"sender={addr}",
                        flush=True,
                    )

                    # 現段階ではAudioだけを処理
                    if track_name != AUDIO_TRACK_NAME:
                        print(
                            f"未対応のTrackなので無視します: "
                            f"{track_name}",
                            flush=True,
                        )
                        continue

                    # MoQで送信する時刻
                    send_time_ns = time.monotonic_ns()

                    # 既存Subscriberが読める形式にする
                    # 先頭4バイト：sequence
                    # 次の8バイト：送信時刻
                    # 残り：Unityから受信したJSON
                    payload = (
                        sequence.to_bytes(4, byteorder="big")
                        + send_time_ns.to_bytes(8, byteorder="big")
                        + data
                    )

                    # MoQのAudio Trackへ1 Group・1 Frameで格納
                    audio_group = audio_track.append_group()
                    audio_group.write_frame(
                        payload,
                        timestamp_us=sequence * 20_000,
                    )
                    audio_group.finish()

                    print(
                        f"MoQ Audio Trackへ格納: "
                        f"sequence={sequence}",
                        flush=True,
                    )

            finally:
                audio_track.finish()
                broadcast.finish()

    finally:
        udp_socket.close()


asyncio.run(main())
