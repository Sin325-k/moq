import socket
import json 

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.bind(("192.168.12.196", 5001))

print("UDP受信待機中...", flush=True)

while True:
    data, addr = sock.recvfrom(65535)
    print(f"受信元: {addr}")
    print(f"データサイズ: {len(data)} bytes")
    print(f"受信データ: {data}")
    
    message = json.loads(data.decode("utf-8"))
    print(f"Track: {message['track']}")
    print(f"Sequence: {message['sequence']}")
