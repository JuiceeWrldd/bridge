"""Dibuja el ícono de Bridge (el mismo puente del favicon) y lo guarda como .ico.

Solo librería estándar: cada tamaño se dibuja píxel a píxel con bordes suavizados
y se guarda como PNG dentro del .ico (Windows lo admite desde Vista).
"""
import struct
import zlib

TAMANOS = (16, 24, 32, 48, 64, 256)
FONDO = (0x19, 0x19, 0x19)
TRAZO = (0xFF, 0xFF, 0xFF)


def _segmentos():
    """Los trazos del favicon (en un lienzo de 64 x 64): [(x1, y1, x2, y2, medio_ancho)]."""
    segs = []
    # arco: M10 40 Q32 14 54 40, ancho 5
    p0, p1, p2 = (10, 40), (32, 14), (54, 40)
    pasos = 24
    prev = p0
    for i in range(1, pasos + 1):
        t = i / pasos
        x = (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0]
        y = (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1]
        segs.append((prev[0], prev[1], x, y, 2.5))
        prev = (x, y)
    # tablero y pilares: M10 44h44 M20 31v13 M32 27v17 M44 31v13, ancho 4
    segs += [(10, 44, 54, 44, 2.0), (20, 31, 20, 44, 2.0), (32, 27, 32, 44, 2.0), (44, 31, 44, 44, 2.0)]
    return segs


def _dist_segmento(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    largo = dx * dx + dy * dy
    t = 0.0 if largo == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / largo))
    ex, ey = px - (x1 + t * dx), py - (y1 + t * dy)
    return (ex * ex + ey * ey) ** 0.5


def _dist_caja_redondeada(px, py, mitad=32.0, radio=14.0):
    qx = abs(px - 32) - (mitad - radio)
    qy = abs(py - 32) - (mitad - radio)
    fuera = (max(qx, 0) ** 2 + max(qy, 0) ** 2) ** 0.5
    return fuera + min(max(qx, qy), 0) - radio


def pixeles(s):
    """RGBA de un ícono de s x s, fila por fila."""
    segs = _segmentos()
    pix = 64.0 / s  # cuánto mide un píxel en el lienzo de 64
    filas = []
    for y in range(s):
        fila = bytearray()
        uy = (y + 0.5) * pix
        for x in range(s):
            ux = (x + 0.5) * pix
            fondo = max(0.0, min(1.0, 0.5 - _dist_caja_redondeada(ux, uy) / pix))
            trazo = 0.0
            if 10 <= uy <= 48 and 6 <= ux <= 58:  # solo donde hay trazos
                for x1, y1, x2, y2, hw in segs:
                    c = (hw - _dist_segmento(ux, uy, x1, y1, x2, y2)) / pix + 0.5
                    if c > trazo:
                        trazo = min(1.0, c)
                        if trazo >= 1.0:
                            break
            color = [round(FONDO[i] + (TRAZO[i] - FONDO[i]) * trazo) for i in range(3)]
            fila += bytes(color + [round(255 * fondo)])
        filas.append(bytes(fila))
    return filas


def png(s):
    def bloque(tipo, datos):
        return struct.pack(">I", len(datos)) + tipo + datos + struct.pack(">I", zlib.crc32(tipo + datos) & 0xFFFFFFFF)
    crudo = b"".join(b"\x00" + f for f in pixeles(s))
    return (b"\x89PNG\r\n\x1a\n"
            + bloque(b"IHDR", struct.pack(">IIBBBBB", s, s, 8, 6, 0, 0, 0))
            + bloque(b"IDAT", zlib.compress(crudo, 9))
            + bloque(b"IEND", b""))


def ico(tamanos=TAMANOS):
    imagenes = [png(s) for s in tamanos]
    cabecera = struct.pack("<HHH", 0, 1, len(tamanos))
    offset = 6 + 16 * len(tamanos)
    entradas = b""
    for s, img in zip(tamanos, imagenes):
        lado = 0 if s >= 256 else s  # en el .ico, 0 significa 256
        entradas += struct.pack("<BBBBHHII", lado, lado, 0, 0, 1, 32, len(img), offset)
        offset += len(img)
    return cabecera + entradas + b"".join(imagenes)


def guardar(ruta, tamanos=TAMANOS):
    with open(ruta, "wb") as f:
        f.write(ico(tamanos))
    return ruta
