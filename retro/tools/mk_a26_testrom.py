#!/usr/bin/env python3
"""Erzeugt riffos-test.a26: eigenes Atari-2600-Testprogramm (4 KB, NTSC) fuer die Retrokonsole.

Zeigt einen Farbverlauf, einen Rahmen und ein bewegliches Symbol.
  Steuerkreuz  = Symbol bewegen        Feuer (A)  = Ton + Farbe
  START/Reset  = Symbol zur Mitte      SELECT     = Muster wechseln
  Linke Schwierigkeit A = doppelt so schnell
Kleiner Ein-Pass-Assembler mit Labels, nur die benoetigten Befehle.
"""
import sys

# TIA / RIOT
VSYNC, VBLANK, WSYNC = 0x00, 0x01, 0x02
COLUP0, COLUPF, COLUBK, CTRLPF = 0x06, 0x08, 0x09, 0x0A
PF0, PF1, PF2, RESP0, GRP0 = 0x0D, 0x0E, 0x0F, 0x10, 0x1B
AUDC0, AUDF0, AUDV0 = 0x15, 0x17, 0x19
HMP0, HMOVE, HMCLR, NUSIZ0 = 0x20, 0x2A, 0x2B, 0x04
INPT4 = 0x0C
SWCHA, SWCHB, INTIM, TIM64T = 0x280, 0x282, 0x284, 0x296
# RAM
POSX, POSY, FRAME, PATTERN, LASTSW, COL, SPEED = 0x80, 0x81, 0x82, 0x83, 0x84, 0x85, 0x86

OPS = {
    ('lda', 'imm'): 0xA9, ('lda', 'zp'): 0xA5, ('lda', 'abs'): 0xAD, ('lda', 'absy'): 0xB9, ('lda', 'absx'): 0xBD,
    ('ldx', 'imm'): 0xA2, ('ldx', 'zp'): 0xA6, ('ldy', 'imm'): 0xA0, ('ldy', 'zp'): 0xA4,
    ('sta', 'zp'): 0x85, ('sta', 'abs'): 0x8D, ('sta', 'zpx'): 0x95, ('stx', 'zp'): 0x86, ('sty', 'zp'): 0x84,
    ('adc', 'imm'): 0x69, ('adc', 'zp'): 0x65, ('sbc', 'imm'): 0xE9, ('sbc', 'zp'): 0xE5,
    ('and', 'imm'): 0x29, ('ora', 'imm'): 0x09, ('eor', 'imm'): 0x49, ('eor', 'zp'): 0x45,
    ('cmp', 'imm'): 0xC9, ('cmp', 'zp'): 0xC5, ('cpx', 'imm'): 0xE0, ('cpy', 'imm'): 0xC0,
    ('inc', 'zp'): 0xE6, ('dec', 'zp'): 0xC6, ('bit', 'zp'): 0x24, ('bit', 'abs'): 0x2C,
    ('jmp', 'abs'): 0x4C, ('jsr', 'abs'): 0x20,
    ('bne', 'rel'): 0xD0, ('beq', 'rel'): 0xF0, ('bcc', 'rel'): 0x90, ('bcs', 'rel'): 0xB0,
    ('bpl', 'rel'): 0x10, ('bmi', 'rel'): 0x30,
}
IMPL = {'sei': 0x78, 'cld': 0xD8, 'txs': 0x9A, 'tax': 0xAA, 'txa': 0x8A, 'tay': 0xA8, 'tya': 0x98,
        'inx': 0xE8, 'dex': 0xCA, 'iny': 0xC8, 'dey': 0x88, 'clc': 0x18, 'sec': 0x38, 'rts': 0x60,
        'asl': 0x0A, 'lsr': 0x4A, 'nop': 0xEA, 'pha': 0x48, 'pla': 0x68}

ORG = 0xF000
code = []      # list of (kind, ...)
labels = {}

def L(name): code.append(('label', name))
def I(op, mode=None, arg=None): code.append(('ins', op, mode, arg))
def DB(data): code.append(('data', bytes(data)))

def size(item):
    if item[0] == 'label': return 0
    if item[0] == 'data': return len(item[1])
    _, op, mode, arg = item
    if mode is None: return 1
    return {'imm': 2, 'zp': 2, 'zpx': 2, 'rel': 2, 'abs': 3, 'absx': 3, 'absy': 3}[mode]

def assemble():
    pc = ORG
    for it in code:
        if it[0] == 'label': labels[it[1]] = pc
        pc += size(it)
    out = bytearray()
    pc = ORG
    for it in code:
        if it[0] == 'data': out += it[1]
        elif it[0] == 'ins':
            _, op, mode, arg = it
            if mode is None:
                out.append(IMPL[op])
            else:
                v = labels[arg] if isinstance(arg, str) else arg
                out.append(OPS[(op, mode)])
                if mode == 'rel':
                    d = v - (pc + 2)
                    assert -128 <= d <= 127, (op, arg, d)
                    out.append(d & 0xFF)
                elif mode in ('abs', 'absx', 'absy'):
                    out += bytes([v & 0xFF, v >> 8])
                else:
                    out.append(v & 0xFF)
        pc += size(it)
    return out

# ---------------- Programm ----------------
L('start')
I('sei'); I('cld'); I('ldx', 'imm', 0xFF); I('txs')
I('lda', 'imm', 0); I('ldx', 'imm', 0)
L('clear'); I('sta', 'zpx', 0); I('inx'); I('bne', 'rel', 'clear')
L('center')
I('lda', 'imm', 64); I('sta', 'zp', POSX)
I('lda', 'imm', 82); I('sta', 'zp', POSY)
I('lda', 'imm', 1); I('sta', 'zp', CTRLPF)          # Playfield spiegeln
I('lda', 'imm', 0x0E); I('sta', 'zp', COLUPF)
I('lda', 'imm', 0x07); I('sta', 'zp', NUSIZ0)        # Spieler vierfach breit

L('frame')
# VSYNC
I('lda', 'imm', 2); I('sta', 'zp', VBLANK); I('sta', 'zp', VSYNC)
I('sta', 'zp', WSYNC); I('sta', 'zp', WSYNC); I('sta', 'zp', WSYNC)
I('lda', 'imm', 0); I('sta', 'zp', VSYNC)
I('lda', 'imm', 43); I('sta', 'abs', TIM64T)
I('inc', 'zp', FRAME)

# Geschwindigkeit: linke Schwierigkeit (SWCHB Bit 6) A = 2 Pixel
I('lda', 'imm', 1); I('sta', 'zp', SPEED)
I('lda', 'abs', SWCHB); I('and', 'imm', 0x40); I('beq', 'rel', 'slow')
I('lda', 'imm', 2); I('sta', 'zp', SPEED)
L('slow')

# Steuerkreuz (SWCHA, low aktiv: Bit7 rechts, 6 links, 5 runter, 4 hoch)
I('lda', 'abs', SWCHA); I('and', 'imm', 0x80); I('bne', 'rel', 'noright')
I('lda', 'zp', POSX); I('clc'); I('adc', 'zp', SPEED); I('cmp', 'imm', 121); I('bcs', 'rel', 'noright'); I('sta', 'zp', POSX)
L('noright')
I('lda', 'abs', SWCHA); I('and', 'imm', 0x40); I('bne', 'rel', 'noleft')
I('lda', 'zp', POSX); I('sec'); I('sbc', 'zp', SPEED); I('bcc', 'rel', 'noleft'); I('sta', 'zp', POSX)
L('noleft')
I('lda', 'abs', SWCHA); I('and', 'imm', 0x20); I('bne', 'rel', 'nodown')
I('lda', 'zp', POSY); I('sec'); I('sbc', 'zp', SPEED); I('cmp', 'imm', 12); I('bcc', 'rel', 'nodown'); I('sta', 'zp', POSY)
L('nodown')
I('lda', 'abs', SWCHA); I('and', 'imm', 0x10); I('bne', 'rel', 'noup')
I('lda', 'zp', POSY); I('clc'); I('adc', 'zp', SPEED); I('cmp', 'imm', 152); I('bcs', 'rel', 'noup'); I('sta', 'zp', POSY)
L('noup')

# Reset-Schalter (SWCHB Bit 0) -> Mitte
I('lda', 'abs', SWCHB); I('and', 'imm', 0x01); I('bne', 'rel', 'noreset')
I('lda', 'imm', 64); I('sta', 'zp', POSX); I('lda', 'imm', 82); I('sta', 'zp', POSY)
L('noreset')
# Select (Bit 1), nur Flanke
I('lda', 'abs', SWCHB); I('and', 'imm', 0x02); I('tax')
I('cmp', 'zp', LASTSW); I('beq', 'rel', 'noselect')
I('stx', 'zp', LASTSW); I('cpx', 'imm', 0); I('bne', 'rel', 'noselect')
I('inc', 'zp', PATTERN)
L('noselect')

# Feuer: Farbe + Ton
I('lda', 'zp', INPT4); I('bmi', 'rel', 'nofire')
I('lda', 'imm', 0x46); I('sta', 'zp', COL)
I('lda', 'imm', 12); I('sta', 'zp', AUDC0)
I('lda', 'zp', POSY); I('lsr'); I('lsr'); I('lsr'); I('eor', 'imm', 0x1F); I('sta', 'zp', AUDF0)
I('lda', 'imm', 10); I('sta', 'zp', AUDV0)
I('jmp', 'abs', 'firedone')
L('nofire')
I('lda', 'imm', 0x1E); I('sta', 'zp', COL)
I('lda', 'imm', 0); I('sta', 'zp', AUDV0)
L('firedone')
I('lda', 'zp', COL); I('sta', 'zp', COLUP0)

# Spieler 0 horizontal setzen
I('lda', 'zp', POSX)
I('sta', 'zp', WSYNC); I('sec')
L('div'); I('sbc', 'imm', 15); I('bcs', 'rel', 'div')
I('eor', 'imm', 7); I('asl'); I('asl'); I('asl'); I('asl')
I('sta', 'zp', HMP0); I('sta', 'zp', RESP0)
I('sta', 'zp', WSYNC); I('sta', 'zp', HMOVE)

# auf Ende VBLANK warten
L('vbwait'); I('lda', 'abs', INTIM); I('bne', 'rel', 'vbwait')
I('sta', 'zp', WSYNC); I('sta', 'zp', HMCLR)
I('lda', 'imm', 0); I('sta', 'zp', VBLANK)

# Sichtbarer Bereich: 192 Zeilen, Y = 192..1
I('ldy', 'imm', 192)
L('kernel')
I('tya'); I('sec'); I('sbc', 'zp', POSY); I('cmp', 'imm', 32); I('bcc', 'rel', 'insprite')
I('lda', 'imm', 0); I('beq', 'rel', 'gotgfx')
L('insprite'); I('lsr'); I('lsr'); I('tax'); I('lda', 'absx', 'gfx')   # 4 Zeilen je Grafikzeile
L('gotgfx'); I('tax')
I('tya'); I('clc'); I('adc', 'zp', FRAME)
I('sta', 'zp', WSYNC)
I('sta', 'zp', COLUBK)
I('stx', 'zp', GRP0)
I('lda', 'absy', 'pf0tab'); I('sta', 'zp', PF0)
I('lda', 'absy', 'pf1tab'); I('sta', 'zp', PF1)
I('lda', 'absy', 'pf2tab'); I('sta', 'zp', PF2)
I('dey'); I('bne', 'rel', 'kernel')

# Overscan
I('sta', 'zp', WSYNC)
I('lda', 'imm', 2); I('sta', 'zp', VBLANK)
I('lda', 'imm', 0); I('sta', 'zp', GRP0); I('sta', 'zp', PF0); I('sta', 'zp', PF1); I('sta', 'zp', PF2)
I('lda', 'imm', 35); I('sta', 'abs', TIM64T)
# SELECT schaltet die Laufgeschwindigkeit des Farbverlaufs um
I('lda', 'zp', PATTERN); I('and', 'imm', 1); I('beq', 'rel', 'ospat')
I('inc', 'zp', FRAME); I('inc', 'zp', FRAME)
L('ospat')
L('oswait'); I('lda', 'abs', INTIM); I('bne', 'rel', 'oswait')
I('jmp', 'abs', 'frame')

# Grafik: Smiley 8x8 (von unten nach oben, Index 0 = unterste Zeile)
L('gfx')
DB([0b00111100, 0b01000010, 0b10011001, 0b10100101, 0b10000001, 0b10100101, 0b01000010, 0b00111100])

# Playfield-Tabellen fuer Y = 0..192 (Index = Y)
def pf(y):
    if y >= 185 or y <= 8:
        return (0xF0, 0xFF, 0xFF)
    return (0x10, 0x00, 0x00)
L('pf0tab'); DB([pf(y)[0] for y in range(193)])
L('pf1tab'); DB([pf(y)[1] for y in range(193)])
L('pf2tab'); DB([pf(y)[2] for y in range(193)])

rom = assemble()
assert len(rom) <= 4096 - 4, len(rom)
image = bytearray([0xFF]) * 4096
image[:len(rom)] = rom
# Reset- und IRQ-Vektor
start = labels['start']
image[0xFFC:0xFFE] = bytes([start & 0xFF, start >> 8])
image[0xFFE:0x1000] = bytes([start & 0xFF, start >> 8])
out = sys.argv[1] if len(sys.argv) > 1 else 'riffos-test.a26'
open(out, 'wb').write(image)
print(f'{out}: {len(rom)} Bytes Code, 4096 Bytes Image')
