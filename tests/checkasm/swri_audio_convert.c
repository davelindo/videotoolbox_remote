/*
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

#include <stdlib.h>
#include <string.h>

#include "config.h"
#include "checkasm.h"
#include "libavutil/avassert.h"
#include "libavutil/cpu.h"
#include "libavutil/mem_internal.h"
#include "libswresample/audioconvert.h"

// Cover several SIMD iterations and a scalar tail.
// Leave space for the unaligned cases.
#define MAX_SAMPLES 49
#define STRIDE FFALIGN(MAX_SAMPLES + 1, 16)

static int compare_s16(const int16_t *ref, const int16_t *dst, int samples, int tolerance)
{
    for (int i = 0; i < samples; i++) {
        if (abs(ref[i] - dst[i]) > tolerance)
            return 1;
    }
    return 0;
}

static int compare_output(const int16_t *ref, const int16_t *dst, const AudioData *out,
                          int simd_frames, int tolerance)
{
    const int planes = out->planar ? out->ch_count : 1;
    const int channels_per_plane = out->planar ? 1 : out->ch_count;
    const int samples = simd_frames * channels_per_plane;
    const int stride = STRIDE * channels_per_plane;

    for (int p = 0; p < planes; p++) {
        // Compare the SIMD prefix with tolerance, then the scalar tail and padding exactly.
        if (compare_s16(ref, dst, samples, tolerance) ||
            memcmp(ref + samples, dst + samples, (stride - samples) * sizeof(*ref)))
            return 1;
        ref += stride;
        dst += stride;
    }
    return memcmp(ref, dst, (SWR_CH_MAX - out->ch_count) * STRIDE * sizeof(*ref));
}

static void check_s16(AudioConvert *ac,
                      enum AVSampleFormat in_fmt, enum AVSampleFormat out_fmt,
                      int channels, int unaligned_src, int unaligned_dst)
{
    static const float values[] = {
        -65536, -32767.5f, -2.5f, -1.5f, -0.75f, -0.5f, -0.25f,
         0.25f, 0.5f, 0.75f, 1.5f, 2.5f, 32766.5f, 32767.5f, 65536,
    };
    const int in_planar = av_sample_fmt_is_planar(in_fmt);
    const int out_planar = av_sample_fmt_is_planar(out_fmt);
    const int planes = in_planar && out_planar ? channels : 1;
    const int samples_per_frame = in_planar || out_planar ? 1 : channels;
    const int step = ARCH_AARCH64 || ARCH_ARM ? 8 : 16;
    // ARM32 NEON can differ from the scalar rounding by one unit.
    const int tolerance = ARCH_ARM && HAVE_NEON && (av_get_cpu_flags() & AV_CPU_FLAG_NEON);
    simd_func_type *simd = ac->simd_f;
    AudioData in = { .ch_count = channels, .bps = sizeof(float), .planar = in_planar };
    AudioData ref = { .ch_count = channels, .bps = sizeof(int16_t), .planar = out_planar };
    AudioData out = ref;
    const uint8_t *src[SWR_CH_MAX] = { 0 };
    LOCAL_ALIGNED_32(float, input, [SWR_CH_MAX * STRIDE]);
    LOCAL_ALIGNED_32(int16_t, output, [SWR_CH_MAX * STRIDE]);
    LOCAL_ALIGNED_32(int16_t, reference, [SWR_CH_MAX * STRIDE]);
    const size_t output_size = SWR_CH_MAX * STRIDE * sizeof(*output);
    declare_func(void, uint8_t **dst, const uint8_t **src, int len);

    for (int ch = 0; ch < channels; ch++) {
        float *samples = input + ch * (in_planar ? STRIDE : 1);
        int offset = ch * (out_planar ? STRIDE : 1);

        // Packed channels share a plane. Shift all of its channel pointers together.
        samples += (in_planar ? ch : 0) == unaligned_src;
        offset  += (out_planar ? ch : 0) == unaligned_dst;

        src[ch] = in.ch[ch] = (uint8_t *)samples;
        ref.ch[ch] = (uint8_t *)(reference + offset);
        out.ch[ch] = (uint8_t *)(output + offset);
        // Keep channel markers distinct even with a one-unit tolerance.
        samples[0] = ch * 0x1p-13f;
        for (int i = 1; i < MAX_SAMPLES; i++)
            samples[i * (in_planar ? 1 : channels)] =
                values[(i - 1 + ch) % FF_ARRAY_ELEMS(values)] * 0x1p-15f;
    }

    for (int count = step; count <= MAX_SAMPLES; count += count < 16 ? step : 1) {
        memset(reference, 0xa5, output_size);
        ac->simd_f = NULL;
        checkasm_call(swri_audio_convert, ac, &ref, &in, count);
        ac->simd_f = simd;

        if (!(count % step)) {
            memset(output, 0xa5, output_size);
            for (int plane = 0; plane < planes; plane++) {
                checkasm_call_checked(simd, out.ch + plane, src + plane,
                                      count * samples_per_frame);
            }
            if (compare_output(reference, output, &out, count, tolerance)) {
                checkasm_fail_func("SIMD output differs at %d frames", count);
                break;
            }
        }

        // Exercise the production dispatcher, including its scalar tails.
        if (count >= 16) {
            memset(output, 0xa5, output_size);
            checkasm_call(swri_audio_convert, ac, &out, &in, count);
            if (compare_output(reference, output, &out, count & ~15, tolerance)) {
                checkasm_fail_func("dispatcher output differs at %d frames", count);
                break;
            }
        }
    }

    bench(simd, out.ch, src, 32 * samples_per_frame);
}

void checkasm_check_swri_audio_convert(void)
{
    static const struct {
        int src, dst;
        const char *suffix;
    } alignment[] = {
        { -1, -1, "" },
#if ARCH_X86
        {  0, -1, "_unaligned_src0" },
        { -1,  0, "_unaligned_dst0" },
        {  1, -1, "_unaligned_src1" },
        { -1,  1, "_unaligned_dst1" },
#endif
    };
    static const enum AVSampleFormat formats[][2] = {
        { AV_SAMPLE_FMT_FLT,  AV_SAMPLE_FMT_S16  },
        { AV_SAMPLE_FMT_FLT,  AV_SAMPLE_FMT_S16P },
        { AV_SAMPLE_FMT_FLTP, AV_SAMPLE_FMT_S16  },
        { AV_SAMPLE_FMT_FLTP, AV_SAMPLE_FMT_S16P },
    };

    for (int f = 0; f < FF_ARRAY_ELEMS(formats); f++) {
        enum AVSampleFormat in_fmt = formats[f][0], out_fmt = formats[f][1];
        const int pack = in_fmt == AV_SAMPLE_FMT_FLTP && out_fmt == AV_SAMPLE_FMT_S16;
        const int unpack = in_fmt == AV_SAMPLE_FMT_FLT && out_fmt == AV_SAMPLE_FMT_S16P;

        for (int channels = 1; channels <= SWR_CH_MAX; channels++) {
            AudioConvert ac;
            AudioConvert *allocated = swri_audio_convert_alloc(out_fmt, in_fmt, channels, NULL, 0);
            CheckasmKey key;

            av_assert0(allocated);
            // A signal can jump out of the test. These converters have no external state.
            ac = *allocated;
            swri_audio_convert_free(&allocated);

            // The scalar and SIMD callbacks use different signatures.
            key = ac.simd_f ? (CheckasmKey)ac.simd_f : (CheckasmKey)ac.conv_f;
            for (int i = 0; i < FF_ARRAY_ELEMS(alignment); i++) {
                const int src = alignment[i].src, dst = alignment[i].dst;

                // Planar-to-planar conversion calls the kernel once per plane.
                if (src >= (pack ? channels : 1) || dst >= (unpack ? channels : 1))
                    continue;
                if (checkasm_check_key(key, "%s_to_%s_%dch%s",
                                       av_get_sample_fmt_name(in_fmt), av_get_sample_fmt_name(out_fmt),
                                       channels, alignment[i].suffix) && ac.simd_f)
                    check_s16(&ac, in_fmt, out_fmt, channels, src, dst);
            }
        }
    }
    report("flt_to_s16");
}
