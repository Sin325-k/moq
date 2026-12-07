import socket
import struct

BIND_IP = "0.0.0.0"
BIND_PORT = 5001
OUTPUT_FILE = "received_test.wav"

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.bind((BIND_IP, BIND_PORT))

print(f"WAV UDP受信待機中: {BIND_IP}:{BIND_PORT}", flush=True)

chunks = {}
expected_total = None

while True:
    packet, addr = sock.recvfrom(65535)

    if len(packet) < 12:
        print("短すぎるパケットを無視しました")
        continue

    magic, sequence, total_chunks = struct.unpack(
        "!4sII", packet[:12]
    )

    if magic != b"WAV1":
        print(f"WAV以外のデータを無視しました: {magic}")
        continue

    chunks[sequence] = packet[12:]

    if expected_total is None:
        expected_total = total_chunks
        print(
            f"WAV受信開始: total={total_chunks}, "
            f"sender={addr}"
        )

    print(
        f"受信: sequence={sequence}/{total_chunks - 1}, "
        f"data={len(packet[12:])} bytes, "
        f"received={len(chunks)}/{total_chunks}",
        flush=True,
    )

    if len(chunks) == expected_total:
        missing = [
            sequence
            for sequence in range(expected_total)
            if sequence not in chunks
        ]

        if missing:
            print(f"不足パケット: {missing}")
            continue

        wav_data = b"".join(
            chunks[sequence]
            for sequence in range(expected_total)
        )

        with open(OUTPUT_FILE, "wb") as wav_file:
            wav_file.write(wav_data)

        print(
            f"WAV復元成功: {OUTPUT_FILE}, "
            f"{len(wav_data)} bytes",
            flush=True,
        )
        break

sock.close()
