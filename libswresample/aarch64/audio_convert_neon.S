/*
 * Copyright (c) 2008 Mans Rullgard <mans@mansr.com>
 * Copyright (c) 2014 Janne Grunau <janne-libav@jannau.net>
 *
 * This file is part of FFmpeg.
 *
 * FFmpeg is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2.1 of the License, or (at your option) any later version.
 *
 * FFmpeg is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * Lesser General Public License for more details.
 *
 * You should have received a copy of the GNU Lesser General Public
 * License along with FFmpeg; if not, write to the Free Software
 * Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA
 */

#include "config.h"
#include "libavutil/aarch64/asm.S"

// Adding 384.0 rounds to a multiple of 1/32768 and leaves the scaled sample in
// the low mantissa bits. Subtract the bias as an integer, then saturate.
.macro  load_bias
        mov             w9,  #0x43c00000
        dup             v31.4s, w9
.endm

// Convert a and b to a.8h.
.macro  convert_8 a, b
        fadd            \a\().4s, \a\().4s, v31.4s
        fadd            \b\().4s, \b\().4s, v31.4s
        sqsub           \a\().4s, \a\().4s, v31.4s
        sqsub           \b\().4s, \b\().4s, v31.4s
        sqxtn           \a\().4h, \a\().4s
        sqxtn2          \a\().8h, \b\().4s
.endm

// Convert v0 and v2 to v0.8h, and v1 and v3 to v1.8h.
.macro  convert_16
        fadd            v0.4s,  v0.4s,  v31.4s
        fadd            v1.4s,  v1.4s,  v31.4s
        fadd            v2.4s,  v2.4s,  v31.4s
        fadd            v3.4s,  v3.4s,  v31.4s
        sqsub           v0.4s,  v0.4s,  v31.4s
        sqsub           v1.4s,  v1.4s,  v31.4s
        sqsub           v2.4s,  v2.4s,  v31.4s
        sqsub           v3.4s,  v3.4s,  v31.4s
        sqxtn           v0.4h,  v0.4s
        sqxtn           v1.4h,  v1.4s
        sqxtn2          v0.8h,  v2.4s
        sqxtn2          v1.8h,  v3.4s
.endm

// The length of all functions is a nonzero multiple of 8.

function swri_oldapi_conv_flt_to_s16_neon, export=1
        load_bias
1:      ldp             q0,  q1,  [x1], #32
        subs            w2,  w2,  #8
        convert_8       v0,  v1
        str             q0,  [x0], #16
        b.ne            1b
        ret
endfunc

function swri_oldapi_conv_fltp_to_s16_2ch_neon, export=1
        load_bias
        ldp             x4,  x5,  [x1]
1:      ldp             q0,  q2,  [x4], #32
        ldp             q1,  q3,  [x5], #32
        subs            w2,  w2,  #8
        convert_16
        zip1            v2.8h,  v0.8h,  v1.8h
        zip2            v3.8h,  v0.8h,  v1.8h
        stp             q2,  q3,  [x0], #32
        b.ne            1b
        ret
endfunc

// Requires at least 3 channels.
function swri_oldapi_conv_fltp_to_s16_nch_neon, export=1
        load_bias
        sbfiz           x12, x3,  #1,  #32
        subs            w3,  w3,  #4
        b.lt            7f

1:      // 4 channels
        ldp             x4,  x5,  [x1], #16
        ldp             x6,  x7,  [x1], #16
        mov             w9,  w2
        mov             x8,  x0
2:      ldr             q0,  [x4], #16
        ldr             q1,  [x5], #16
        ldr             q2,  [x6], #16
        ldr             q3,  [x7], #16
        subs            w9,  w9,  #4
        convert_16
        zip1            v2.8h,  v0.8h,  v1.8h
        zip2            v3.8h,  v0.8h,  v1.8h
        zip1            v0.4s,  v2.4s,  v3.4s
        zip2            v1.4s,  v2.4s,  v3.4s
.irp reg, 0, 1
        mov             x10, v\reg\().d[1]
        str             d\reg, [x8]
        str             x10, [x8, x12]
        add             x8,  x8,  x12, lsl #1
.endr
        b.ne            2b
        subs            w3,  w3,  #4
        add             x0,  x0,  #8
        b.ge            1b

        // The low bits of w3 still hold the number of channels left.
        tbz             w3,  #1,  4f
        // 2 channels
        ldp             x4,  x5,  [x1], #16
        mov             w9,  w2
        mov             x8,  x0
3:      ldp             q0,  q2,  [x4], #32
        ldp             q1,  q3,  [x5], #32
        subs            w9,  w9,  #8
        convert_16
        zip1            v2.8h,  v0.8h,  v1.8h
        zip2            v3.8h,  v0.8h,  v1.8h
.irp reg, v2.d[0], v2.d[1], v3.d[0], v3.d[1]
        mov             x10, \reg
        lsr             x11, x10, #32
        str             w10, [x8]
        str             w11, [x8, x12]
        add             x8,  x8,  x12, lsl #1
.endr
        b.ne            3b
        add             x0,  x0,  #4

4:      tbz             w3,  #0,  6f
        // 1 channel
        ldr             x4,  [x1]
5:      ldp             q0,  q1,  [x4], #32
        subs            w2,  w2,  #8
        convert_8       v0,  v1
.irp reg, v0.s[0], v0.s[1], v0.s[2], v0.s[3]
        mov             w10, \reg
        lsr             w11, w10, #16
        strh            w10, [x0]
        strh            w11, [x0, x12]
        add             x0,  x0,  x12, lsl #1
.endr
        b.ne            5b
6:      ret

7:      // Exactly 3 channels
        ldp             x4,  x5,  [x1]
        ldr             x6,  [x1, #16]
8:      ldp             q0,  q2,  [x4], #32
        ldp             q1,  q3,  [x5], #32
        subs            w2,  w2,  #8
        convert_16
        ldp             q2,  q3,  [x6], #32
        convert_8       v2,  v3
        st3             {v0.8h, v1.8h, v2.8h}, [x0], #48
        b.ne            8b
        ret
endfunc
