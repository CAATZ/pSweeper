# main.py — PSP BaryonSweeper battery emulator (service mode) for the Raspberry Pi Pico.
# MicroPython port of khubik2/pysweeper. UART0 on GP0/GP1 at 19200 8E1.
# DEBUG_LEVEL: 0=ERROR 1=INFO 2=DEBUG 3=TRACE.

from machine import UART
import time
import ucryptolib
from neopixel import Neopixel
import sys

DEBUG_LEVEL = 2
ECHO_TEST   = True

def _ts():
    t = time.ticks_ms()
    return "{:d}.{:03d}".format(t//1000, t%1000)

def log(level, *args):
    if level <= DEBUG_LEVEL:
        print(_ts(), *args)

def log_exc(prefix, e):
    try:
        log(0, prefix, repr(e))
        sys.print_exception(e)
    except:
        print(prefix, repr(e))
        sys.print_exception(e)

def hexs(b) -> str:
    try:
        if isinstance(b, (bytes, bytearray, memoryview)):
            if len(b) == 0:
                return "∅"
            return bytes(b).hex().upper()
        return str(b)
    except Exception as e:
        return "<hexs_err:{}>".format(repr(e))

# Status LED
numpix = 1
pixels = Neopixel(numpix, 0, 16, "GRB")
pixels.brightness(10)

YELLOW = (255, 100, 0)
ORANGE = (255, 50, 0)
GREEN  = (0, 255, 0)
BLUE   = (0, 0, 255)
RED    = (255, 0, 0)
PINK   = (255, 105, 180)
VIOLET = (143, 0, 255)

def led(c):
    try:
        pixels.set_pixel(0, c)
        pixels.show()
    except:
        pass

led(YELLOW)

# Keys and challenge secrets live in a separate, git-ignored module so this file
# never contains real secrets. Copy keys.example.py -> keys.py and fill it in.
from keys import (
    keystore,
    challenge1_secret,
    challenge2_secret,
    go_key1,
    go_key2,
    go_secret,
)

newmap = [0x00,0x04,0x08,0x0C, 0x01,0x05,0x09,0x0D, 0x02,0x06,0x0A,0x0E, 0x03,0x07,0x0B,0x0F]

def MatrixSwap(key_bytes) -> bytearray:
    temp = bytearray(16)
    for i in range(16):
        temp[i] = key_bytes[newmap[i]]
    return temp

def MixChallenge1(version, challenge: bytes):
    data = [0]*16
    secret1 = bytes.fromhex(challenge1_secret[version])
    data[0x00] = secret1[0x00]; data[0x04] = secret1[0x01]; data[0x08] = secret1[0x02]; data[0x0C] = secret1[0x03]
    data[0x01] = secret1[0x04]; data[0x05] = secret1[0x05]; data[0x09] = secret1[0x06]; data[0x0D] = secret1[0x07]
    data[0x02] = challenge[0x00]; data[0x06] = challenge[0x01]; data[0x0A] = challenge[0x02]; data[0x0E] = challenge[0x03]
    data[0x03] = challenge[0x04]; data[0x07] = challenge[0x05]; data[0x0B] = challenge[0x06]; data[0x0F] = challenge[0x07]
    return bytes(data)

def MixChallenge2(version, challenge: bytes):
    data = [0]*16
    secret2 = bytes.fromhex(challenge2_secret[version])
    data[0x00] = challenge[0x00]; data[0x04] = challenge[0x01]; data[0x08] = challenge[0x02]; data[0x0C] = challenge[0x03]
    data[0x01] = challenge[0x04]; data[0x05] = challenge[0x05]; data[0x09] = challenge[0x06]; data[0x0D] = challenge[0x07]
    data[0x02] = secret2[0x00]; data[0x06] = secret2[0x01]; data[0x0A] = secret2[0x02]; data[0x0E] = secret2[0x03]
    data[0x03] = secret2[0x04]; data[0x07] = secret2[0x05]; data[0x0B] = secret2[0x06]; data[0x0F] = secret2[0x07]
    return bytes(data)

def aes_ecb_encrypt(key: bytes, block16: bytes) -> bytes:
    aes = ucryptolib.aes(key, 1)
    return aes.encrypt(block16)

def aes_cbc_decrypt(key: bytes, iv16: bytes, data16: bytes) -> bytes:
    aes = ucryptolib.aes(key, 2, iv16)
    return aes.decrypt(data16)

def aes_cbc_encrypt(key: bytes, iv16: bytes, data16: bytes) -> bytes:
    aes = ucryptolib.aes(key, 2, iv16)
    return aes.encrypt(data16)

def swap_even_odd_inplace(bb: bytearray):
    for i in range(0, len(bb), 2):
        bb[i], bb[i+1] = bb[i+1], bb[i]

def sum8(bb: bytes) -> int:
    s = 0
    for x in bb:
        s = (s + (x & 0xFF)) & 0xFF
    return s

def frame_checksum_byte(frame_wo_csum: bytes) -> int:
    return (255 - sum8(frame_wo_csum)) & 0xFF

def checksum_ok_raw(hello: bytes, pkt_len: bytes, opcode: bytes, payload: bytes, csum: bytes) -> bool:
    if not csum or len(csum) != 1:
        return False
    total = (sum8(hello + pkt_len + opcode + payload) + csum[0]) & 0xFF
    return total == 0xFF

BAUDRATE = 19200
BITS_PER_BYTE = 12   # conservative bits/byte for read-timeout budgeting
BYTES_PER_SEC = BAUDRATE // BITS_PER_BYTE

def calc_timeout_ms(nbytes: int, base_ms: int = 80, slack_ms: int = 120) -> int:
    line_ms = int((nbytes * 1000) / max(1, BYTES_PER_SEC))
    return base_ms + line_ms + slack_ms

def uart_read_exact(u: UART, n: int, timeout_ms: int = None) -> bytes:
    # Read exactly n bytes; the timeout clock resets whenever a byte arrives.
    if timeout_ms is None:
        timeout_ms = calc_timeout_ms(n)
    out = bytearray()
    last = time.ticks_ms()
    while len(out) < n:
        want = n - len(out)
        chunk = u.read(want)
        if chunk:
            out.extend(chunk)
            last = time.ticks_ms()
        else:
            if time.ticks_diff(time.ticks_ms(), last) > timeout_ms:
                raise OSError("uart_read_exact timeout waiting {} bytes (got {})".format(n, len(out)))
            time.sleep_ms(1)
    return bytes(out)

def write_with_checksum(u: UART, header_hex: str, payload: bytes):
    try:
        header_bytes = bytes.fromhex(header_hex)
    except Exception as e:
        log_exc("header fromhex failed:", e)
        return
    frame_wo = header_bytes + payload
    cs_b = frame_checksum_byte(frame_wo)
    led(ORANGE)
    try:
        u.write(frame_wo)
        u.write(bytes([cs_b]))
        led(GREEN)
        log(3, "TX hdr=", header_hex, " payload=", hexs(payload), " csum=", "{:02X}".format(cs_b))
    except Exception as e:
        led(PINK)
        log_exc("UART write_with_checksum failed:", e)

def _uart_drain(u: UART, max_ms: int = 50):
    t0 = time.ticks_ms()
    n = 0
    while u.any():
        chunk = u.read()
        n += len(chunk) if chunk else 0
        if time.ticks_diff(time.ticks_ms(), t0) > max_ms:
            break
    if n and DEBUG_LEVEL >= 2:
        log(2, "Drained UART bytes:", n)

def test_serial_port(u: UART, timeout_ms: int = 800) -> bool:
    _uart_drain(u)
    testline = b"The quick brown fox jumps over the lazy dog. 1234567890\n"
    log(2, "Echo test ->", testline)
    try:
        u.write(testline)
    except Exception as e:
        log_exc("Echo write failed:", e)
        return False
    start = time.ticks_ms()
    buf = bytearray()
    while time.ticks_diff(time.ticks_ms(), start) < timeout_ms:
        if u.any():
            try:
                chunk = u.read()
            except Exception as e:
                log_exc("Echo read failed:", e)
                return False
            if chunk:
                buf.extend(chunk)
                if b'\n' in buf:
                    idx = buf.index(b'\n') + 1
                    got = bytes(buf[:idx])
                    log(2, "Echo got <-", got)
                    return (got == testline)
        time.sleep_ms(1)
    log(1, "Echo test timeout; received:", hexs(buf) if buf else b"")
    return False

# 8E1: parity=0 is EVEN, 1 stop bit. 2 stop bits breaks auth on the RP2040 + PSP.
uart = UART(0, baudrate=19200, tx=0, rx=1, bits=8, parity=0, stop=1)
log(1, "Starting PSP BaryonSweeper emulator (service mode)...")
log(1, "UART0 @19200 8E1 on TX=GP0 RX=GP1")

if ECHO_TEST:
    log(1, "Running UART echo self-test…")
    if not test_serial_port(uart):
        log(0, "No port echo detected. Check TX↔RX and GND (or disable ECHO_TEST). Continuing anyway.")
        led(RED)
        time.sleep_ms(500)
    else:
        log(1, "Echo OK.")
    led(GREEN)

serialn = bytearray.fromhex("FFFFFFFF")   # service-mode serial
swap_even_odd_inplace(serialn)
running = True
challenge1b = bytearray(16)
last_version = None
MAX_MSG = 224

while running:
    try:
        if uart.any() >= 1:
            hello = uart.read(1)
            if not hello:
                continue
            if hello not in (b'\x5A', b'\xA5'):
                if DEBUG_LEVEL >= 3:
                    log(3, "Skipping stray byte:", hexs(hello))
                continue

            led(BLUE)

            try:
                pkt_len = uart_read_exact(uart, 1, calc_timeout_ms(1))
                opcode  = uart_read_exact(uart, 1, calc_timeout_ms(1))

                if pkt_len != b'\x02':
                    msglen = int.from_bytes(pkt_len, "little") - 2
                    if msglen < 0 or msglen > MAX_MSG:
                        log(0, "Bad length (desync?):", int.from_bytes(pkt_len,"little"), "-> msglen", msglen, " hello=", hexs(hello))
                        led(PINK)
                        continue   # desync — re-sync on the next 0x5A/0xA5
                    payload = uart_read_exact(uart, msglen, calc_timeout_ms(msglen))
                    csum    = uart_read_exact(uart, 1,   calc_timeout_ms(1))
                else:
                    payload = b''
                    csum    = uart_read_exact(uart, 1, calc_timeout_ms(1))

            except OSError as re_timeout:
                log(1, "RX timeout during frame:", repr(re_timeout))
                led(PINK)
                _uart_drain(uart, 2)
                led(GREEN)
                continue

            if not checksum_ok_raw(hello, pkt_len, opcode, payload, csum):
                log(0, "Checksum FAIL (violet). hello=", hexs(hello), "len=", hexs(pkt_len),
                      "op=", hexs(opcode), "payload=", hexs(payload), "cs=", hexs(csum))
                led(VIOLET)
                time.sleep_ms(5)
                led(GREEN)
                continue

            if hello == b'\x5A':
                log(2, "RX5A hello= 5A  len=", hexs(pkt_len), " opcode=", hexs(opcode),
                       " payload=", hexs(payload), " csum=", hexs(csum))
            else:
                log(2, "RXA5 hello= A5  len=", hexs(pkt_len), " opcode=", hexs(opcode),
                       " payload=", hexs(payload), " csum=", hexs(csum))

            # A5 frames are PSP-1000 status/echo frames: log and ignore.
            if hello == b'\xA5':
                led(GREEN)
                continue

            op = opcode[0]
            try:
                if op == 0x01:
                    log(2, "OP 0x01: battery capacity -> reply")
                    write_with_checksum(uart, "a50506", bytes.fromhex("10C306"))

                elif op == 0x0C:
                    log(2, "OP 0x0C: battery SN ->", hexs(serialn))
                    write_with_checksum(uart, "a50606", serialn)

                elif op == 0x80:
                    log(2, "OP 0x80: Challenge1, payload=", hexs(payload))
                    if len(payload) < 9:
                        log(0, "OP 0x80 invalid payload length:", len(payload))
                        led(PINK)
                        continue
                    version = payload[0]
                    last_version = version
                    key_hex = keystore.get(version, None)
                    has_s1 = (version in challenge1_secret)
                    log(2, "Version:", hex(version), " key_found=", bool(key_hex), " ch1_secret=", has_s1)

                    if not key_hex or not has_s1:
                        response1 = b'\xFF' * 16
                        log(1, "OP 0x80 fallback: missing key or challenge1_secret for", hex(version))
                        for i in range(16): challenge1b[i] = 0
                    else:
                        req = payload[1:9]
                        mixed = MixChallenge1(version, req)
                        k = bytes.fromhex(key_hex)
                        c1a = aes_ecb_encrypt(k, bytes(MatrixSwap(mixed)))
                        second = bytearray(16); second[:] = c1a[:]
                        c1b = MatrixSwap(aes_ecb_encrypt(k, bytes(second)))
                        for i in range(16): challenge1b[i] = c1b[i]
                        response1 = c1a[0:8] + c1b[0:8]

                    write_with_checksum(uart, "a51206", response1)

                elif op == 0x81:
                    log(2, "OP 0x81: Challenge2, payload=", hexs(payload))
                    version = last_version if last_version is not None else 0
                    key_hex = keystore.get(version, None)
                    has_s2 = (version in challenge2_secret)
                    log(2, "Version (from 0x80):", hex(version), " key_found=", bool(key_hex), " ch2_secret=", has_s2)

                    if (not key_hex) or (not has_s2) or (not any(challenge1b)):
                        response2 = b'\xFF' * 16
                        if not key_hex:
                            log(1, "OP 0x81 fallback: missing key for", hex(version))
                        if not has_s2:
                            log(1, "OP 0x81 fallback: missing challenge2_secret for", hex(version))
                        if not any(challenge1b):
                            log(1, "OP 0x81 fallback: challenge1b is empty (no prior successful 0x80?)")
                    else:
                        data2 = MixChallenge2(version, challenge1b[0:8])
                        k = bytes.fromhex(key_hex)
                        c2 = aes_ecb_encrypt(k, bytes(MatrixSwap(data2)))
                        response2 = aes_ecb_encrypt(k, c2)

                    write_with_checksum(uart, "a51206", response2)

                    if version in (0xEB, 0xB3):
                        try:
                            hdr = bytes.fromhex("5A0201")
                            csb = frame_checksum_byte(hdr)
                            uart.write(hdr + bytes([csb]))
                            log(3, "TX hdr=5A0201 csum={:02X}".format(csb))
                        except Exception as e:
                            log_exc("UART write EB/B3 quirk failed:", e)

                elif op == 0x90:
                    log(2, "OP 0x90: PSP Go handshake, payload=", hexs(payload))
                    iv = bytes(16)
                    if len(payload) >= 0x28:
                        block = payload[0x08:0x28]
                        payload_dec = aes_cbc_decrypt(go_key1, iv, block)
                        payload91 = payload_dec[8:16] + payload_dec[0:8] + bytes(16)
                        valid = (payload_dec[0x10:0x20] == go_secret)
                        log(2, "Go secret valid:", valid)
                        resp2 = aes_cbc_decrypt(go_key2, iv, payload91)
                        write_with_checksum(uart, "a52a062001000082828282", resp2)
                    else:
                        log(0, "OP 0x90 payload too short:", len(payload))
                        led(PINK)

                elif op == 0x03:
                    write_with_checksum(uart, "a50406", bytes.fromhex("3610"))
                elif op == 0x07:
                    write_with_checksum(uart, "a50406", bytes.fromhex("0807"))
                elif op == 0x0B:
                    write_with_checksum(uart, "a50406", bytes.fromhex("0F00"))
                elif op == 0x09:
                    write_with_checksum(uart, "a50406", bytes.fromhex("0104"))
                elif op == 0x02:
                    write_with_checksum(uart, "a50306", bytes.fromhex("1B"))
                elif op == 0x04:
                    write_with_checksum(uart, "a50406", bytes.fromhex("6810"))
                elif op == 0x16:
                    write_with_checksum(uart, "a51306", b"SonyEnergyDevices")
                elif op == 0x0D:
                    write_with_checksum(uart, "a50706", bytes.fromhex("9D10102814"))
                elif op == 0x08:
                    write_with_checksum(uart, "a50406", bytes.fromhex("E204"))
                else:
                    log(1, "Unknown opcode:", hex(op))

            except Exception as op_err:
                log_exc("Opcode handler exception:", op_err)
                led(PINK)

            led(GREEN)

        else:
            time.sleep_ms(1)

    except Exception as e:
        log_exc("Loop exception:", e)
        led(PINK)
        time.sleep_ms(10)
