#include "test_vocab_files.h"
#include "../harmony/sdk/src/main/cpp/arm_dispatch.h"
#include "offline_ai/model_paths.h"
#include <cassert>
#include <cstdlib>
#include <future>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <string>
#include <vector>
#include <thread>

#include "offline_ai/audio_dsp.h"
#include "offline_ai/core_session.h"
#include "offline_ai/sentence_committer.h"
#include "offline_ai/speaker_clusterer.h"
#include "offline_ai/text_processing.h"
#include "offline_ai/transcript_assembler.h"
#include "offline_ai/utf8_utils.h"
#include "offline_ai/vad_endpoint.h"
#include "../src/partial_timing.h"
#include "../src/speech_tempo.h"

using namespace offline_ai;

namespace {

SpeakerExtractOut mock_campp_extract(const float* samples, size_t n) {
    double mean = 0.0;
    for (size_t i = 0; i < n; ++i) mean += samples[i];
    if (n > 0) mean /= static_cast<double>(n);
    std::vector<float> emb = (mean >= 0.0) ? std::vector<float>{1.0f, 0.0f, 0.0f, 0.0f}
                                           : std::vector<float>{0.0f, 1.0f, 0.0f, 0.0f};
    return {emb, static_cast<float>(n) / 16000.0f, false, true};
}

void test_self_multi_anchor_and_gray_zone() {
    const auto sens = SensitivityConfig::from_id("STANDARD");
    const std::vector<float> zh_anchor = {1, 0, 0, 0};
    const std::vector<float> en_anchor = {0, 1, 0, 0};
    const std::vector<float> probe_en = {0.1f, 0.99f, 0, 0};

    const auto max_sim = SelfVoiceMatcher::max_anchor_similarity(probe_en, {zh_anchor, en_anchor});
    assert(max_sim.has_value() && *max_sim > 0.95f);

    const auto dec_self = RoutingPolicy::decide_from_fields("en", "zh", 2.4f, max_sim, true, sens);
    assert(dec_self.role == SpeakerRole::Self);
    assert(!dec_self.should_translate);

    const auto gray_self = RoutingPolicy::decide_from_fields("zh", "zh", 2.0f, 0.46f, true, sens);
    assert(gray_self.role == SpeakerRole::Self);
    assert(!gray_self.should_translate);

    const auto gray_other = RoutingPolicy::decide_from_fields("en", "zh", 2.0f, 0.46f, true, sens);
    assert(gray_other.role == SpeakerRole::Other);
    assert(gray_other.should_translate);
    std::cout << "[PASS] test_self_multi_anchor_and_gray_zone\n";
}

void test_speaker_clusterer_fast_gating_and_ahc_merge() {
    SpeakerClusterer tracker(6, 1.2f, 0.58f, 0.44f);
    const std::vector<float> emb_a = {1, 0, 0, 0, 0, 0, 0, 0};
    const std::vector<float> emb_b = {0, 1, 0, 0, 0, 0, 0, 0};
    const std::vector<float> emb_c = {0, 0, 1, 0, 0, 0, 0, 0};

    assert(tracker.assign_other_speaker(1, emb_a, 2.2f, 0.0f, false).speaker_id == "A");
    assert(tracker.assign_other_speaker(2, emb_c, 0.6f, 0.0f, true).speaker_id == "A");
    assert(tracker.speaker_count() == 1);
    assert(tracker.assign_other_speaker(3, emb_c, 2.5f, 0.45f, false).speaker_id == "A");
    assert(tracker.speaker_count() == 1);
    assert(tracker.assign_other_speaker(4, emb_b, 2.2f, 0.0f, false).speaker_id == "B");
    assert(tracker.speaker_count() == 2);

    // Cosine 0.52 (< 0.58 matchThreshold, < 0.68 AHC) stays distinct A and B
    SpeakerClusterer distinct(6, 1.2f, 0.58f, 0.44f);
    distinct.assign_other_speaker(20, {1, 0, 0, 0}, 2.2f, 0.0f, false);
    const auto d_res = distinct.assign_other_speaker(
        21, {0.52f, std::sqrt(1.0f - 0.52f * 0.52f), 0, 0}, 2.2f, 0.0f, false
    );
    assert(d_res.speaker_id == "B");
    assert(distinct.speaker_count() == 2);

    assert(tracker.rename_speaker("A", "Alex"));
    assert(tracker.display_name_for("A") == "Alex");

    const auto snap = tracker.snapshot();
    assert(tracker.merge_speakers("B", "A"));
    assert(tracker.speaker_count() == 1);

    tracker.restore(snap);
    assert(tracker.speaker_count() == 2);
    assert(tracker.display_name_for("A") == "Alex");

    // Slow-track AHC merge when cosine >= 0.68
    SpeakerClusterer tracker_ahc(6, 1.2f, 0.78f, 0.44f);
    tracker_ahc.assign_other_speaker(10, {1.0f, 0, 0, 0}, 2.5f, 0.0f, false);
    const auto split_res = tracker_ahc.assign_other_speaker(
        11, {0.68f, std::sqrt(1.0f - 0.68f * 0.68f), 0, 0}, 2.5f, 0.0f, false
    );
    assert(split_res.revisions.size() == 1);
    assert(split_res.speaker_id == "A");
    assert(tracker_ahc.speaker_count() == 1);

    // Ghost speaker C guard when k=2 (best=0.55 vs sec=0.35, margin 0.20 >= 0.15)
    SpeakerClusterer dialogue;
    assert(dialogue.assign_other_speaker(1, emb_a, 1.25f, 0, false).speaker_id == "A");
    assert(dialogue.assign_other_speaker(2, emb_b, 0.95f, 0, false).speaker_id == "B");
    assert(dialogue.assign_other_speaker(3, emb_a, 1.0f, 0, false).speaker_id == "A");
    assert(dialogue.assign_other_speaker(4, emb_c, 1.0f, 0, false).speaker_id.empty());
    assert(dialogue.speaker_count() == 2);

    SpeakerClusterer ghost_guard(6, 1.4f, 0.56f, 0.45f);
    ghost_guard.assign_other_speaker(1, {1, 0, 0, 0}, 2.5f, 0, false);
    ghost_guard.assign_other_speaker(2, {0, 1, 0, 0}, 2.5f, 0, false);
    const std::vector<float> excited_a = {0.55f, 0.35f, std::sqrt(1.0f - 0.55f * 0.55f - 0.35f * 0.35f), 0};
    const auto g_out = ghost_guard.assign_other_speaker(3, excited_a, 2.0f, 0, false);
    assert(g_out.speaker_id == "A");
    assert(ghost_guard.speaker_count() == 2);
    std::cout << "[PASS] test_speaker_clusterer_fast_gating_and_ahc_merge\n";
}

void test_same_speaker_continuation_and_hymt_prompt() {
    assert(!TranscriptAssembler::is_closed_sentence("我觉得这个方案其实"));
    assert(TranscriptAssembler::is_closed_sentence("我觉得这个方案可以。"));

    const std::string p1 = HyMtPromptBuilder::build_direct_prompt("Hello world.", "zh");
    const std::string p2 = HyMtPromptBuilder::build_direct_prompt("I agree with him.", "zh");
    const std::string p_fr = HyMtPromptBuilder::build_direct_prompt("Hello world.", "fr");
    const std::string expected_prefix = "将以下文本翻译为中文，注意只需要输出翻译后的结果，不要额外解释：";
    assert(utf8::starts_with(p1, expected_prefix));
    assert(p1.find("参考上面的信息") == std::string::npos);
    assert(utf8::starts_with(p2, expected_prefix));
    assert(p2.find("Hello world.") == std::string::npos);
    assert(utf8::starts_with(p_fr, "将以下文本翻译为法语"));

    assert(HyMtPromptBuilder::has_echoed_prompt("仅作语境，勿译：Hello"));
    assert(HyMtPromptBuilder::has_echoed_prompt("仅做语境：Hello"));
    assert(HyMtPromptBuilder::has_echoed_prompt("参考上面的信息，把下面的文本翻译成中文"));
    assert(HyMtPromptBuilder::sanitize_output("[说话人 B]：我同意他的看法。") == "我同意他的看法。");
    assert(HyMtPromptBuilder::sanitize_output("前文译文\n待翻译文本：我也同意。") == "我也同意。");
    assert(HyMtPromptBuilder::sanitize_output("译文：我也同意。") == "我也同意。");

    const std::string screenshot_leak =
        "但哈佛大学刚刚发布了一项关于职场中人工智能的新研究，作为一名人工智能工程师，我真的感到震惊。\n\n"
        "待翻译文本:\n我把我能找到的所有内容都浓缩进了这个视频里。所以我想看看人工智能是如何让工作变慢的。";
    assert(HyMtPromptBuilder::has_echoed_prompt(screenshot_leak));
    assert(HyMtPromptBuilder::sanitize_output(screenshot_leak) ==
           "我把我能找到的所有内容都浓缩进了这个视频里。所以我想看看人工智能是如何让工作变慢的。");
    std::cout << "[PASS] test_same_speaker_continuation_and_hymt_prompt\n";
}

void test_text_lid_clause_splitter_and_normalizer() {
    assert(detect_text_language("你好，今天开会吗？", "auto") == "zh");
    assert(detect_text_language("今天下午三点开会", "auto") == "zh");
    assert(detect_text_language("Hello everyone, let us begin.", "auto") == "en");
    assert(detect_text_language("Nvidia sales records in May", "auto") == "en");
    assert(detect_text_language("おはようございます", "auto") == "ja");
    assert(detect_text_language("안녕하세요 반갑습니다", "auto") == "ko");
    assert(detect_text_language("Hello", "ja") == "ja");
    assert(normalize_source_lang_lock("FR") == "fr");
    assert(normalize_source_lang_lock("DE") == "de");
    assert(normalize_source_lang_lock("unknown") == "auto");
    assert(TranscriptAssembler::join_original_text("put them on the.", "sell list") == "put them on the. sell list");
    assert(TranscriptAssembler::join_original_text("今天下午", "三点开会") == "今天下午三点开会");

    const auto clauses = ClauseSplitter::split_for_streaming(
        "大家好，欢迎来到今天的鸿蒙原生架构评审会议。我们先看一下端侧延迟数据。"
    );
    assert(clauses.size() == 2);
    assert(ClauseSplitter::split_for_streaming("苹果、香蕉、橘子，还有西瓜、葡萄。").size() == 1);

    // Decimal & thousands guards
    assert(ClauseSplitter::split_for_streaming("英伟达这个季度营收增长了1.6亿美元，超出预期。").size() == 1);
    assert(ClauseSplitter::split_for_streaming("Revenue grew by 1.6 billion dollars this quarter.").size() == 1);

    assert(TextNormalizer::normalize("营收增长了1.6亿美元。", "zh") == "营收增长了一点六亿美元。");
    assert(TextNormalizer::normalize("增长3.5%，共计1,600万。", "zh") == "增长百分之三点五，共计1600万。");
    assert(TextNormalizer::normalize("提升到12.05倍", "zh") == "提升到十二点零五倍");
    assert(TextNormalizer::read_integer_zh("10005") == "一万零五");
    assert(TextNormalizer::read_integer_zh("1005") == "一千零五");
    assert(TextNormalizer::read_integer_zh("100000000") == "一亿");
    assert(TextNormalizer::read_number_zh("0.75") == "零点七五");
    assert(TextNormalizer::normalize("Revenue was $1,600,000.", "en") == "Revenue was $1600000.");

    // Matcha-TTS bilingual supported language flags
    assert(KokoroTtsEngine::is_supported_lang("zh"));
    assert(KokoroTtsEngine::is_supported_lang("en"));
    assert(!KokoroTtsEngine::is_supported_lang("th"));
    assert(!KokoroTtsEngine::is_supported_lang("vi"));

    // Qwen3 ASR language mapping & model LID routing
    assert(map_qwen3_language_to_code("Chinese") == "zh");
    assert(map_qwen3_language_to_code(" english ") == "en");
    assert(map_qwen3_language_to_code("Japanese") == "ja");
    assert(map_qwen3_language_to_code("Korean") == "ko");
    assert(map_qwen3_language_to_code("Cantonese") == "yue");
    assert(map_qwen3_language_to_code("French") == "fr");
    assert(map_qwen3_language_to_code("German") == "de");
    assert(map_qwen3_language_to_code("Spanish") == "es");
    assert(map_qwen3_language_to_code("Russian") == "ru");
    assert(map_qwen3_language_to_code("Portuguese") == "pt");
    assert(map_qwen3_language_to_code("Italian") == "it");
    assert(map_qwen3_language_to_code("Thai") == "th");
    assert(map_qwen3_language_to_code("Vietnamese") == "vi");
    assert(map_qwen3_language_to_code("").empty());
    assert(map_qwen3_language_to_code("Klingon").empty());

    const auto sens = SensitivityConfig::from_id("STANDARD");
    // Tentative 'en' never vetoes translation
    const auto tent_dec = RoutingPolicy::decide("en", LanguageBasis::Tentative, 2.0f, 0.22f, "en", true, sens);
    assert(tent_dec.role == SpeakerRole::Other && tent_dec.should_translate);
    // Model-reported LID is trusted
    const auto same_lang_other = RoutingPolicy::decide("en", LanguageBasis::Model, 2.0f, 0.20f, "en", true, sens);
    assert(same_lang_other.role == SpeakerRole::Other && !same_lang_other.should_translate);
    const auto diff_lang_other = RoutingPolicy::decide("en", LanguageBasis::Model, 2.0f, 0.20f, "zh", true, sens);
    assert(diff_lang_other.role == SpeakerRole::Other && diff_lang_other.should_translate);
    const auto fallback_self = RoutingPolicy::decide("en", LanguageBasis::Model, 2.0f, 0.20f, "en", false, sens);
    assert(fallback_self.role == SpeakerRole::Self && !fallback_self.should_translate);
    std::cout << "[PASS] test_text_lid_clause_splitter_and_normalizer\n";
}

void test_vad_endpoint_and_pcm_wav_decode() {
    const std::vector<float> voice(3200, 0.2f);
    const std::vector<float> silence(3200, 0.0f);

    // 1. Streaming endpoint lossless invariant
    VadEndpoint ep;
    size_t streamed = 0;
    bool started = false;
    bool ended = false;
    size_t end_len = 0;

    auto feed = [&](const std::vector<float>& f) {
        const auto t = ep.accept_endpoint_frame(f.data(), f.size(), false);
        if (t.started) {
            started = true;
            streamed += t.pre_roll_audio.size();
        }
        if (!t.live_frame.empty()) streamed += t.live_frame.size();
        if (t.ended) {
            ended = true;
            end_len = t.end_audio.size();
        }
    };
    feed(silence);
    for (int i = 0; i < 4; ++i) feed(voice);
    for (int i = 0; i < 6; ++i) feed(silence);
    assert(started && ended);
    assert(streamed == end_len);

    // 2. Pause tail drain
    ep.accept_endpoint_frame(voice.data(), voice.size(), false);
    ep.accept_endpoint_frame(voice.data(), voice.size(), false);
    const auto tail = ep.drain_pause_tail();
    assert(tail.size() >= 6400);
    ep.accept_endpoint_frame(voice.data(), voice.size(), false);
    assert(ep.drain_pause_tail(true).size() == voice.size());
    assert(ep.drain_pause_tail(true).empty());

    // A late partial must never consume the portion VAD can rewind.
    static_assert(VadEndpoint::kMaxPreviewSamples == 25200 * 16);
    VadEndpoint rewind;
    std::vector<float> frame(640, 0.2f);
    for (size_t pos = 0; pos < VadEndpoint::kMaxEndpointSamples; pos += frame.size()) {
        const auto tick = rewind.accept_endpoint_frame(frame.data(), frame.size(), false);
        if (pos + frame.size() == VadEndpoint::kMaxEndpointSamples) {
            assert(tick.ended && !tick.remainder_start.empty());
            assert(tick.end_audio.size() >= VadEndpoint::kMaxPreviewSamples);
            assert(tick.end_audio.size() + tick.remainder_start.size() == VadEndpoint::kMaxEndpointSamples);
        }
        if (pos + frame.size() == VadEndpoint::kMaxPreviewSamples)
            std::fill(frame.begin(), frame.end(), 0.03f);
    }

    // A long monologue must reach ASR in bounded, lossless pieces even
    // if no intermediate hypothesis is stable enough to allow a soft reset.
    for (const auto* name : {"FAST", "BALANCED", "LONG"}) {
        VadEndpoint continuous;
        const auto preset = VadPresetConfig::from_id(name);
        continuous.set_preset(preset);
        assert(preset.max_speech_sec * 16000 == VadEndpoint::kMaxEndpointSamples);
        size_t delivered = 0;
        for (int i = 0; i < 200; ++i) {
            const auto tick = continuous.accept_endpoint_frame(voice.data(), voice.size(), false);
            if (tick.ended) {
                assert(tick.end_cause == "maxLength");
                assert(tick.end_audio.size() <= Qwen3AsrEngine::kMaxStreamPcmSamples);
                delivered += tick.end_audio.size();
            }
        }
        assert(delivered > 0);
        assert(delivered + continuous.drain_pause_tail().size() == 200 * voice.size());
    }

    // 3. 28s streaming endpoint trailing pause valley split avoids mid-speech chop
    {
        std::vector<float> long_utt(160000, 0.0f);
        for (size_t i = 0; i < long_utt.size(); ++i) {
            const bool in_valley = (i >= 128000 && i < 134400);
            long_utt[i] = in_valley ? 0.0f : (0.12f * std::sin(0.1f * static_cast<float>(i)));
        }
        const int valley = VadEndpoint::find_trailing_pause_valley(long_utt, 5600);
        assert(valley >= 128000 && valley <= 134400);
    }

    // 4. Raw PCM16LE & 44-byte WAV decode
    int16_t raw_i16[4] = {16384, -16384, 0, 32767};
    std::vector<float> decoded;
    assert(VadEndpoint::decode_pcm_or_wav(reinterpret_cast<const uint8_t*>(raw_i16), sizeof(raw_i16), decoded));
    assert(decoded.size() == 4);
    assert(std::abs(decoded[0] - 0.5f) < 0.001f);
    assert(std::abs(decoded[1] + 0.5f) < 0.001f);

    uint8_t wav[48] = {};
    std::memcpy(wav + 0, "RIFF", 4);
    std::memcpy(wav + 8, "WAVE", 4);
    std::memcpy(wav + 12, "fmt ", 4);
    uint32_t fmt_sz = 16;
    std::memcpy(wav + 16, &fmt_sz, 4);
    std::memcpy(wav + 36, "data", 4);
    uint32_t data_sz = 4;
    std::memcpy(wav + 40, &data_sz, 4);
    int16_t s0 = 16384;
    int16_t s1 = -8192;
    std::memcpy(wav + 44, &s0, 2);
    std::memcpy(wav + 46, &s1, 2);
    assert(VadEndpoint::decode_pcm_or_wav(wav, sizeof(wav), decoded));
    assert(decoded.size() == 2);
    assert(std::abs(decoded[0] - 0.5f) < 0.001f);
    assert(std::abs(decoded[1] + 0.25f) < 0.001f);
    std::cout << "[PASS] test_vad_endpoint_and_pcm_wav_decode\n";
}

void test_campp_sliding_window_and_sentence_split() {
    SpeakerClusterer clusterer;

    // 1. Pure single speaker stays 1 turn
    SpeakerSegmentSlice pure_seg;
    pure_seg.segment_id = 10;
    pure_seg.start_ms = 0;
    pure_seg.end_ms = 6000;
    pure_seg.samples.assign(96000, 0.2f);
    pure_seg.cause = "silence";
    const auto pure_out = SpeakerSwitchAnalyzer::split_by_speaker_change(true, clusterer, pure_seg, mock_campp_extract);
    assert(pure_out.size() == 1);
    assert(pure_out[0].segment_id == 10);

    // 2. Glued A (3.0s) + 120ms valley + B (3.0s) splits near 3.0s
    std::vector<float> glued(96000, 0.0f);
    std::fill(glued.begin(), glued.begin() + 47000, 0.2f);
    std::fill(glued.begin() + 49000, glued.end(), -0.2f);
    SpeakerSegmentSlice glued_seg;
    glued_seg.segment_id = 11;
    glued_seg.start_ms = 1000;
    glued_seg.end_ms = 7000;
    glued_seg.samples = glued;
    glued_seg.cause = "maxLength";
    const auto split_out = SpeakerSwitchAnalyzer::split_by_speaker_change(true, clusterer, glued_seg, mock_campp_extract);
    assert(split_out.size() == 2);
    assert(split_out[0].segment_id == 11);
    assert(split_out[0].cause == "speakerSwitch");
    assert(split_out[1].cause == "maxLength");
    assert(split_out[0].samples.size() + split_out[1].samples.size() == glued.size());
    assert(std::abs(static_cast<int64_t>(split_out[0].samples.size()) - 48000) <= 6400);

    // 3. Mid-stream probe
    assert(SpeakerSwitchAnalyzer::probe_mid_stream_speaker_switch(true, clusterer, pure_seg.samples.data(), pure_seg.samples.size(), mock_campp_extract) == 0);
    const size_t probe_cut = SpeakerSwitchAnalyzer::probe_mid_stream_speaker_switch(true, clusterer, glued.data(), glued.size(), mock_campp_extract);
    assert(probe_cut > 0 && std::abs(static_cast<int64_t>(probe_cut) - 48000) <= 6400);

    // 4. Sentence-boundary card split guard
    clusterer.assign_other_speaker(1, {1, 0, 0, 0}, 2.0f, 0.0f, false, true);
    SpeakerAnalysis short_b{1, {0, 1, 0, 0}, std::nullopt, 0.8f, 0.0f, false, 10};
    // 0.8s < 0.85s with only 1 cluster -> must NOT split
    assert(!SpeakerSwitchAnalyzer::should_split_sentence_card(true, clusterer, "A", short_b));
    SpeakerAnalysis long_a{1, {1, 0, 0, 0}, std::nullopt, 2.0f, 0.0f, false, 10};
    assert(!SpeakerSwitchAnalyzer::should_split_sentence_card(true, clusterer, "A", long_a));
    SpeakerAnalysis long_b{1, {0, 1, 0, 0}, std::nullopt, 2.0f, 0.0f, false, 10};
    assert(SpeakerSwitchAnalyzer::should_split_sentence_card(true, clusterer, "A", long_b));
    // A short turn may return to a known voice but never bootstrap one.
    short_b.low_quality = true;
    short_b.clean_sec = 0.78f;
    assert(!SpeakerSwitchAnalyzer::should_split_sentence_card(true, clusterer, "A", short_b));
    clusterer.assign_other_speaker(2, short_b.embedding, 2.0f, 0.0f, false, true);
    assert(SpeakerSwitchAnalyzer::should_split_sentence_card(true, clusterer, "A", short_b));
    assert(!SpeakerSwitchAnalyzer::should_split_sentence_card(false, clusterer, "A", short_b));
    assert(!SpeakerSwitchAnalyzer::should_split_sentence_card(true, clusterer, "B", short_b));
    const auto known = clusterer.assign_other_speaker(3, short_b.embedding, 0.78f, 0.0f, true, true);
    assert(known.speaker_id == "B" && known.revisions.empty());
    for (int ms : {400, 650, 749, 750, 780, 850, 899, 900}) {
        for (float sim : {0.55f, 0.659f, 0.66f, 0.78f}) {
            for (float margin : {0.1f, 0.249f, 0.25f, 0.58f}) {
                for (float overlap : {0.0f, 0.2f, 0.4f}) {
                    const bool expect = ms >= 750 && ms < 900 && sim >= 0.66f &&
                                        margin >= 0.25f && overlap < 0.2f;
                    assert(SpeakerSwitchAnalyzer::split_from_probe(
                        {"B", sim, margin, 2}, "A", ms / 1000.f, true, overlap) == expect);
                }
            }
        }
    }
    std::cout << "[PASS] test_campp_sliding_window_and_sentence_split\n";
}

void test_question_voice_sample() {
    // 500 ms question, 200 ms gap, 500 ms reply. Never edit the ASR input.
    std::vector<float> audio(19200, 0.05f);
    std::fill(audio.begin() + 8000, audio.begin() + 11200, 0.0f);
    const auto original = audio;
    assert(short_question_voice_samples_16k(audio.data(), audio.size(), 0.0028f) == 8000);
    assert(audio == original);
    // A shorter pause, trailing silence or a quiet lead-in must not cut the sample.
    assert(short_question_voice_samples_16k(audio.data(), 11200, 0.0028f) == 11200);
    audio[8000] = 0.25f;
    assert(short_question_voice_samples_16k(audio.data(), audio.size(), 0.0028f) == audio.size());
    std::fill(audio.begin(), audio.begin() + 11200, 0.0f);
    assert(short_question_voice_samples_16k(audio.data(), audio.size(), 0.0028f) == audio.size());
}

void test_partial_hop_after_reset() {
    // A minimum inside continuous speech must not become a reset boundary.
    std::vector<float> speech(16000, 0.05f);
    std::fill(speech.begin() + 7680, speech.begin() + 8320, 0.0001f);
    const auto cut = find_lowest_energy_valley(speech.data(), speech.size(), 6400, 9600, 640, 320);
    assert(cut == 8000);
    assert(!quiet_reset_boundary_16k(speech.data(), speech.size(), cut, cut, 0.0028f));
    std::fill(speech.begin() + 7040, speech.begin() + 8960, 0.0003f);
    assert(quiet_reset_boundary_16k(speech.data(), speech.size(), cut, cut, 0.0028f));
    // A real pause after a new word must not move the boundary past it.
    assert(!quiet_reset_boundary_16k(speech.data(), speech.size(), 6400, cut, 0.0028f));
    assert(quiet_reset_boundary_16k(speech.data(), speech.size(), 7040, cut, 0.0028f));
    speech[7040] = 0.25f;
    assert(!quiet_reset_boundary_16k(speech.data(), speech.size(), cut, cut, 0.0028f));
    assert(!quiet_reset_boundary_16k(speech.data(), speech.size(), cut, 0, 0.0028f));
    assert(!quiet_reset_boundary_16k(speech.data(), speech.size(), cut, speech.size(), 0.0028f));

    using offline_ai::detail::aligned_partial_hop;
    // 2.91, 3.07 and 3.15 seconds of carried PCM in the two-speaker replay.
    assert(aligned_partial_hop(0, 2910 * 16, false) == 1090 * 16);
    assert(aligned_partial_hop(0, 3070 * 16, false) == 1000 * 16);
    assert(aligned_partial_hop(0, 3150 * 16, false) == 1000 * 16);
    assert(aligned_partial_hop(0, 3000 * 16, false) == 1000 * 16);
    assert(aligned_partial_hop(0, 3000 * 16 + 1, false) == 1000 * 16);

    // Do not change steady-state, short overlap or warm-device pacing.
    for (size_t n = 0; n <= 5 * 16000; ++n) {
        const size_t rem = 32000 - n % 32000;
        const size_t aligned = rem >= 16000 ? rem : rem + 32000;
        assert(aligned_partial_hop(n, 0, false) == aligned);
        assert(aligned_partial_hop(0, n, true) == aligned);
        if (n < 32000) assert(aligned_partial_hop(0, n, false) == aligned);
        else {
            const auto hop = aligned_partial_hop(0, n, false);
            assert(hop >= 16000 && hop <= 32000 && hop <= aligned);
        }
    }
}

void test_keep_real_replies() {
    for (const auto& reply : {"No.", "No. I said yes.", "No. No. I said yes.", "No, I didn't."}) {
        SentenceCommitter c;
        c.rebase_after_soft_reset(10, "Did you say no?");
        assert(c.extract_live_preview_tail(reply) == reply);
        assert(!c.flush_final(reply, 12).committed.empty());
    }
    SentenceCommitter zh;
    zh.rebase_after_soft_reset(10, u8"你说的是对？");
    assert(zh.flush_final(u8"对。", 12).committed.size() == 1);

    // A real continuation is already visible before the audio window rolls.
    // An echoed fragment only appears at the start of the new window.
    const auto reset = [](const std::string& sentence, const std::string& tail,
                          const std::string& replay, const std::string& expected) {
        SentenceCommitter c;
        c.on_partial(sentence + " " + tail, 9);
        const auto update = c.on_partial(sentence + " " + tail + " more", 10);
        assert(update.committed.size() == 1);
        c.rebase_after_soft_reset(update.committed.front().end_sec, update.committed.front().text);
        assert(c.extract_live_preview_tail(replay) == expected);
        const auto result = c.flush_final(replay, 5);
        assert(result.committed.size() == 1 && result.committed.front().text == expected);
    };
    reset("I find it outrageous.", "Frankly, all", "Outrageous, frankly, all against the law.",
          "frankly, all against the law.");
    reset("It was meant for China.", "I heard you", "For China, I heard you speak.",
          "I heard you speak.");
    reset("In the event that he does not.", "In the event that he is",
          "In the event that he does not appear.", "In the event that he does not appear.");

    const std::string question = "Did you receive the advice from your lawyer?";
    const std::string answer = "My lawyer gave me that advice.";
    for (const std::string& revised : {"Did you receive advice from your lawyer?",
                                      "Did you really receive the advice from your lawyer?",
                                      "Did you receive the advice from your lawyer?"}) {
        SentenceCommitter c;
        c.on_partial(question + " My lawyer.", 3);
        assert(c.on_partial(question + " " + answer, 4.2).committed.size() == 1);
        const auto result = c.flush_final(revised + " " + answer, 7);
        assert(result.committed.size() == 1 && result.committed.front().text == answer);
    }
}

void test_sentence_committer_guards_and_soft_reset() {
    // Pauses may confirm a phrase even if the next update changes its period to a comma.
    const std::string phrase = "Our experiment showed a real improvement in daily performance";
    // A 1.72 s partial ends one 40 ms frame after the last measured pause.
    const size_t pending = 27520, probe = 26880;
    assert(recent_quiet_probe_16k(pending, 0, probe));
    assert(!recent_quiet_probe_16k(pending + 1, 0, probe));
    assert(!recent_quiet_probe_16k(pending, 0, 0));
    assert(!recent_quiet_probe_16k(pending, 0, pending + 1));
    assert(!recent_quiet_probe_16k(pending, 320, probe));
    for (const size_t mark : {size_t(0), probe - 1, probe}) {
        SentenceCommitter delayed;
        delayed.on_partial(phrase + ".", 8.74, recent_quiet_probe_16k(pending, 0, mark));
        const auto next = delayed.on_partial(phrase + ", according to Doctor Smith.", 10.02);
        assert(next.committed.size() == (mark == probe ? 1u : 0u));
        if (mark == probe) {
            assert(next.committed.front().text == phrase + ".");
            assert(next.uncommitted_text == "according to Doctor Smith.");
        }
    }
    SentenceCommitter quiet;
    assert(quiet.on_partial(phrase + ".", 4.2, true).committed.empty());
    const auto resumed = quiet.on_partial(phrase + ", according to the latest figures.", 5.7);
    assert(resumed.committed.size() == 1 && resumed.committed[0].text == phrase + ".");
    assert(std::abs(resumed.committed[0].end_sec - 4.2) < 0.001);
    assert(resumed.uncommitted_text == "according to the latest figures.");
    assert(quiet.native_committed_prefix() == phrase + ",");
    auto rest = quiet.flush_final(phrase + ", according to the latest figures.", 6.0);
    assert(rest.committed.size() == 1 && rest.committed[0].text == "according to the latest figures.");
    SentenceCommitter continuous;
    continuous.on_partial(phrase + ".", 4.2);
    assert(continuous.on_partial(phrase + ", according to the latest figures.", 5.7).committed.empty());
    // A complete sentence repeated verbatim before another internal boundary
    // can be released without committing any of the new, revisable speech.
    const std::string repeated = "Perfect. Let us run the full benchmark suite on the phone before shipping.";
    SentenceCommitter dialogue;
    assert(dialogue.on_partial(repeated, 4.0).committed.empty());
    auto handoff = dialogue.on_partial(repeated + " Agreed. I want.", 5.4);
    assert(handoff.committed.size() == 1 && handoff.committed[0].text == repeated);
    assert(dialogue.native_committed_prefix() == repeated);
    assert(handoff.uncommitted_text == "Agreed. I want.");
    auto revised_tail = dialogue.flush_final(repeated + " Agreed. I will check it.", 7.0);
    assert(revised_tail.committed.size() == 1 && revised_tail.committed[0].text == "Agreed. I will check it.");
    for (const auto& sample : std::vector<std::pair<std::string, std::string>>{
             {repeated, repeated + " Agreed."}, {repeated, repeated + " Agreed. I."},
             {repeated, repeated + " continuing the same idea."},
             {repeated, repeated + " Dr. Smith is here."},
             {repeated, repeated.substr(0, repeated.size()-1) + ", agreed. I want."},
             {"We should finish.", "We should finish. Agreed. I want."},
             {"We would like to prepare everything for the.", "We would like to prepare everything for the. Yes. We"},
             {"The amount that we expect to spend is 3.", "The amount that we expect to spend is 3.5 percent. Next."}}) {
        SentenceCommitter pending;
        pending.on_partial(sample.first, 3.0);
        assert(pending.on_partial(sample.second, 4.5).committed.empty());
    }
    SentenceCommitter revised;
    revised.on_partial(phrase + ".", 4.2, true);
    assert(revised.on_partial("Our experiment showed no improvement in daily performance, sadly.", 5.7).committed.empty());
    for (const std::string stem : {"We are ready", "I should have given the report to Dr",
                                   "We expect to make this information available to"}) {
        SentenceCommitter fragment;
        fragment.on_partial(stem + ".", 3.2, true);
        assert(fragment.on_partial(stem + ", more details", 4.5).committed.empty());
    }
    SentenceCommitter decimal;
    decimal.on_partial("The new forecast puts the current rate at 3.", 4.0, true);
    assert(decimal.on_partial("The new forecast puts the current rate at 3.5 percent", 5.2).committed.empty());
    SentenceCommitter chinese;
    const std::string report = "技术团队已经完成了所有必要的准备工作";
    chinese.on_partial(report + "。", 4.5, true);
    auto confirmed = chinese.on_partial(report + "，接下来我们", 5.8);
    assert(confirmed.committed.size() == 1 && confirmed.committed[0].text == report + "。");
    assert(confirmed.uncommitted_text == "接下来我们");

    // 1. Dangling / chunk-end synthetic period guard
    SentenceCommitter c(1);
    assert(c.on_partial("I believe every model company does distillation, whether it's.", 3.0).committed.empty());
    assert(c.on_partial("I believe every model company does distillation, whether it's.", 3.8).committed.empty());

    // 2. Full multi-sentence streaming flow with Dr., Mister., 3.5, U.S., commas
    SentenceCommitter c1(10);
    assert(c1.on_partial("Harvard just released a new study on artificial intelligence in the workplace. According to", 4.5).committed.empty());
    const auto u1 = c1.on_partial(
        "Harvard just released a new study on artificial intelligence in the workplace. According to Dr. Smith, productivity dropped by 3.5",
        5.8
    );
    assert(u1.committed.size() == 1);
    assert(u1.committed[0].text == "Harvard just released a new study on artificial intelligence in the workplace.");
    assert(std::abs(u1.committed[0].start_sec - 0.0) < 0.01);
    // Acoustic boundary estimates sentence end before the trailing "According to" already spoken at 4.5s
    assert(u1.committed[0].end_sec > 3.5 && u1.committed[0].end_sec < 4.4);
    assert(utf8::starts_with(u1.uncommitted_text, "According to Dr. Smith"));

    assert(c1.on_partial(
        "Harvard just released a new study on artificial intelligence in the workplace. According to Dr. Smith and Mister. Peter, productivity dropped by 3.5 percent across the U.S. market, and teams saw slower review cycles",
        9.2
    ).committed.empty());

    assert(c1.on_partial(
        "Harvard just released a new study on artificial intelligence in the workplace. According to Dr. Smith and Mister. Peter, productivity dropped by 3.5 percent across the U.S. market. So we checked",
        11.0
    ).committed.empty());

    const auto u4 = c1.on_partial(
        "Harvard just released a new study on artificial intelligence in the workplace. According to Dr. Smith and Mister. Peter, productivity dropped by 3.5 percent across the U.S. market. So we checked the data closely.",
        12.0
    );
    assert(u4.committed.size() == 1);
    assert(u4.committed[0].text == "According to Dr. Smith and Mister. Peter, productivity dropped by 3.5 percent across the U.S. market.");
    assert(std::abs(u4.committed[0].start_sec - u1.committed[0].end_sec) < 0.01);
    assert(u4.committed[0].end_sec > 9.6 && u4.committed[0].end_sec < 10.9);

    const auto uf = c1.flush_final(
        "Harvard just released a new study on artificial intelligence in the workplace.  According to Dr. Smith and Mister. Peter, productivity dropped by 3.5 percent across the U.S. market. So we checked the data closely.",
        13.5
    );
    assert(uf.committed.size() == 1);
    assert(uf.committed[0].text == "So we checked the data closely.");
    assert(std::abs(uf.committed[0].end_sec - 13.5) < 0.01);

    // 3. Multi-sentence catchup proportional timestamps
    SentenceCommitter c_batch(11);
    c_batch.on_partial("First full sentence here. Second longer sentence in the batch. Third", 9.0);
    const auto b_out = c_batch.on_partial("First full sentence here. Second longer sentence in the batch. Third sentence starts", 10.0);
    assert(b_out.committed.size() == 2);
    assert((b_out.committed[0].end_sec - b_out.committed[0].start_sec) > 2.5);
    assert((b_out.committed[1].end_sec - b_out.committed[1].start_sec) > 3.0);

    // 4. Min-length guard & Chinese sentence commit
    SentenceCommitter c2(2);
    c2.on_partial("Perfect. Let us run the benchmark now. Next", 2.0);
    const auto m2 = c2.on_partial("Perfect. Let us run the benchmark now. Next step", 3.0);
    assert(m2.committed.size() == 1);
    assert(m2.committed[0].text == "Perfect. Let us run the benchmark now.");

    SentenceCommitter c_zh(3);
    c_zh.on_partial("今天天气真不错。我们出去", 2.0);
    const auto m_zh = c_zh.on_partial("今天天气真不错。我们出去散步吧。", 3.2);
    assert(m_zh.committed.size() == 1);
    assert(m_zh.committed[0].text == "今天天气真不错。");

    // 5. P3 soft reset hint, rebase, English & Chinese echo stripping
    SentenceCommitter comm(99);
    comm.on_partial("We built the fastest AI computer in the", 8.0);
    comm.on_partial("We built the fastest AI computer in the world. Now let me", 9.4);
    const auto sr1 = comm.on_partial("We built the fastest AI computer in the world. Now let me explain why.", 10.6);
    assert(sr1.committed.size() == 1 && sr1.committed[0].sentence_idx == 0);
    const auto hint = comm.get_soft_reset_hint();
    assert(hint.est_boundary_sec < 9.4 && hint.est_boundary_sec >= 8.0);
    assert(hint.min_search_sec <= hint.est_boundary_sec && hint.max_search_sec >= hint.est_boundary_sec);

    comm.rebase_after_soft_reset(8.5, sr1.committed[0].text);
    assert(comm.soft_reset_count() == 1);
    assert(std::abs(comm.base_time_sec() - 8.5) < 0.001);
    assert(comm.committed_text().empty());
    assert(comm.extract_live_preview_tail("the world. Now let") == "Now let");

    const auto r1 = comm.on_partial("the world. Now let me explain why. Next", 2.2);
    assert(r1.committed.empty());
    assert(r1.uncommitted_text == "Now let me explain why. Next");

    const auto r2 = comm.on_partial("the world. Now let me explain why. Next we scale.", 3.4);
    assert(r2.committed.size() == 1);
    assert(r2.committed[0].sentence_idx == 1);
    assert(r2.committed[0].text == "Now let me explain why.");
    // Monotonic after SoftReset: never backtracks before sr1.committed[0].end_sec
    assert(r2.committed[0].start_sec >= sr1.committed[0].end_sec - 0.001);
    assert(r2.committed[0].end_sec > 9.8 && r2.committed[0].end_sec < 10.7);
    assert(comm.native_committed_prefix() == "the world. Now let me explain why.");
    assert(comm.extract_live_preview_tail("the world. Now let me explain why. Next we scale") == "Next we scale");

    const auto rf = comm.flush_final("the world. Now let me explain why. Next we scale up fast.", 13.0);
    assert(rf.committed.size() == 1);
    assert(rf.committed[0].sentence_idx == 2);
    assert(rf.committed[0].text == "Next we scale up fast.");
    assert(std::abs(rf.committed[0].end_sec - 13.0) < 0.01);

    SentenceCommitter label;
    label.rebase_after_soft_reset(11.4, "That is great news.");
    assert(label.extract_live_preview_tail("News: Did we fix it?") == "Did we fix it?");
    assert(label.extract_live_preview_tail("Local news: Did we fix it?") == "Local news: Did we fix it?");
    assert(label.extract_live_preview_tail("News:feed") == "News:feed");
    assert(label.extract_live_preview_tail("News:") == "News:");
    const auto after_label = label.flush_final("News: Did we fix it?", 4.0);
    assert(after_label.committed.size() == 1 && after_label.committed[0].text == "Did we fix it?");
    SentenceCommitter number;
    number.rebase_after_soft_reset(2.0, "We chose 2026.");
    assert(number.extract_live_preview_tail("2026: A summary.") == "2026: A summary.");

    SentenceCommitter zh_comm(100);
    zh_comm.rebase_after_soft_reset(9.0, "我们研发了全球最快的芯片。");
    assert(zh_comm.extract_live_preview_tail("芯片。接下来介绍架构") == "接下来介绍架构");
    const auto zhf = zh_comm.flush_final("芯片。接下来介绍端侧架构。", 12.0);
    assert(zhf.committed.size() == 1);
    assert(zhf.committed[0].text == "接下来介绍端侧架构。");
    std::cout << "[PASS] test_sentence_committer_guards_and_soft_reset\n";
}

void test_transcript_assembler_hold_live_and_sentences() {
    // 1. Live partial + sentence-level assembler + merge continuation + card split + SELF card
    TranscriptAssembler s(0);
    const int64_t card1 = s.allocate_record_id();
    assert(s.upsert_live_tail(card1, "Harvard released", "en", 1000, true));
    assert(s.subtitles().size() == 1 && s.subtitles()[0].unstable_tail == "Harvard released");

    CommitSentenceParams sp0;
    sp0.card_id = card1; sp0.role = SpeakerRole::Other; sp0.speaker_id = "A"; sp0.lang = "en";
    sp0.sentence_text = "Harvard released a new study."; sp0.sentence_idx = 0; sp0.start_sec = 0; sp0.end_sec = 2.5;
    sp0.should_translate = true; sp0.captured_at_ms = 2500; sp0.asr_ms = 180; sp0.speaker_ms = 35;
    sp0.remaining_tail = "It was surprising"; sp0.is_final_turn_end = false;
    const auto r0 = s.commit_sentence_to_card(sp0);
    assert(r0.utterance.has_value());
    assert(s.subtitles()[0].sentences.size() == 1);
    assert(s.subtitles()[0].sentences[0].state == "translating");
    assert(s.subtitles()[0].unstable_tail == "It was surprising");

    TranslationChunk tc;
    tc.utterance_id = r0.utterance->utterance_id;
    tc.record_id = card1;
    tc.sentence_idx = 0;
    tc.text = "哈佛发布了一项新研究。";
    tc.final = true;
    tc.translate_ms = 850;
    assert(s.apply_translation_chunk(tc, 3400));
    assert(s.subtitles()[0].sentences[0].state == "done");
    assert(s.subtitles()[0].translated_text.value_or("") == "哈佛发布了一项新研究。");

    const int64_t card2 = s.allocate_record_id();
    CommitSentenceParams sp1 = sp0;
    sp1.card_id = card2; sp1.is_new_card = true; sp1.prev_card_id = card1; sp1.speaker_id = "B";
    sp1.sentence_text = "Thanks for sharing that update."; sp1.sentence_idx = 1;
    sp1.remaining_tail = ""; sp1.is_final_turn_end = true;
    assert(s.commit_sentence_to_card(sp1).utterance.has_value());
    assert(s.subtitles().size() == 2);
    assert(!s.subtitles()[0].is_streaming_asr && s.subtitles()[0].unstable_tail.empty());
    assert(s.subtitles()[1].speaker_id == "B");

    const int64_t self_id = s.allocate_record_id();
    CommitSentenceParams sp_self = sp1;
    sp_self.card_id = self_id; sp_self.prev_card_id = card2; sp_self.role = SpeakerRole::Self;
    sp_self.speaker_id = ""; sp_self.lang = "zh"; sp_self.sentence_text = "好的，我明白了。";
    sp_self.should_translate = false; sp_self.sentence_idx = 2;
    assert(!s.commit_sentence_to_card(sp_self).utterance.has_value());
    assert(s.subtitles().size() == 3 && s.subtitles()[2].role == SpeakerRole::Self);
    std::cout << "[PASS] test_transcript_assembler_hold_live_and_sentences\n";
}

void test_core_session_state_undo_and_json() {
    InferenceScheduler sched;
    std::vector<SessionEvent> events;
    CoreSession session(nullptr, nullptr, &sched);
    session.set_event_callback([&](const SessionEvent& ev) {
        events.push_back(ev);
    });

    SubtitleCard c;
    c.id = 1;
    c.role = SpeakerRole::Other;
    c.detected_lang = "en";
    c.original_text = "Hello team.";
    c.translated_text = "大家好。";
    c.speaker_id = "A";
    c.timestamp_ms = 1700000000000;
    c.sentences.push_back({0, "Hello team.", "大家好。", "done", "A", 0.0, 1.5, 1});

    SpeakerProfile sp{"A", "说话人 A", "", 0, 1};
    session.load_session_records({c}, {sp});
    assert(session.current_subtitles().size() == 1);
    assert(session.current_speakers().size() == 1);

    assert(session.rename_speaker("A", "Alex"));
    assert(session.current_speakers()[0].display_name() == "Alex");

    const std::string sub_json = session.current_subtitles_json();
    assert(sub_json.find("\"originalText\":\"Hello team.\"") != std::string::npos);
    assert(sub_json.find("\"translatedText\":\"大家好。\"") != std::string::npos);

    assert(!session.clear_subtitles_with_undo().empty());
    assert(session.current_subtitles().empty());
    assert(session.undo_clear_subtitles());
    assert(session.current_subtitles().size() == 1);

    session.release_all();
    sched.shutdown();
    std::cout << "[PASS] test_core_session_state_undo_and_json\n";
}

void test_speech_tempo() {
    for (float speed : {1.0f, 1.4f}) {
        const auto tempo = speech_tempo(speed);
        for (size_t n : {2u, 3u, 4u, 5u, 7u, 12u}) {
            const auto params = matcha_params(tempo, true, n);
            assert(params.length == 1.f && params.noise == 0.5f);
            assert(matcha_params(tempo, false, n).length == tempo.length_scale);
        }
        for (size_t n : {0u, 1u, 13u, 44u})
            assert(matcha_params(tempo, true, n).length == tempo.length_scale);
    }
    const auto slow = speech_tempo(0.9f);
    assert(matcha_params(slow, true, 7).length == slow.length_scale);
    for (int n : {1, 2}) {
        std::vector<float> short_mel(80 * n, 0.0f);
        short_mel.front() = 1; short_mel.back() = 2;
        auto original = short_mel;
        int frames = n;
        compress_mel_time(short_mel, frames, speech_tempo(1.5f).compression);
        assert(frames == n && short_mel == original);
    }
    for (float rate : {1.2f, 1.4f}) {
        for (size_t backlog : {0u, 85u, 160u, 400u}) {
            assert(playback_rate(rate, backlog, true) == rate);
            assert(playback_rate(rate, backlog, false) == rate);
        }
        // Each band has a different one-frame transient, including both ends.
        const auto tempo = speech_tempo(rate);
        assert(tempo.length_scale == speech_tempo(1.05f).length_scale);
        assert(speech_tempo(0.9f).compression == 1.0f);
        int frames = 40;
        std::vector<float> mel(80 * frames, 0);
        for (int k = 0; k < 80; ++k) mel[k * frames + k % frames] = float(k + 1);
        compress_mel_time(mel, frames, tempo.compression);
        assert(frames == (rate == 1.2f ? 35 : 30));
        assert(mel.size() == 80u * frames);
        for (int k = 0; k < 80; ++k) {
            float sum = 0;
            for (int i = 0; i < frames; ++i) sum += mel[k * frames + i];
            assert(std::abs(sum * tempo.compression - (k + 1)) < 0.001f);
        }
    }
    assert(playback_rate(0.9f, 200, true) > 0.9f);
}

void test_kokoro_tts_preprocess_and_speakers() {
    // Chinese decimals, percents, integers, and years
    assert(KokoroTtsEngine::preprocess_text("今年营收增长了1.6亿，同比增长23.5%。", "zh") ==
           "今年营收增长了一点六亿，同比增长百分之二十三点五。");
    assert(KokoroTtsEngine::preprocess_text("2026年营收1,600万。", "zh") ==
           "二零二六年营收一千六百万。");

    // English decimals, percents, dollars
    assert(KokoroTtsEngine::preprocess_text("Revenue reached 1.6 billion dollars, up 23.5%.", "en") ==
           "Revenue reached one point six billion dollars, up twenty three point five percent.");
    assert(KokoroTtsEngine::preprocess_text("Cost was $1,600.", "en") ==
           "Cost was one thousand six hundred dollars.");

    // Dash / separator / fullwidth / auto-lang normalization (prevents Matcha reading "--"/"—" as "减")
    assert(KokoroTtsEngine::preprocess_text("我希望下一次国会--很可能就此通过相关法规--能对此保持审慎态度。", "zh") ==
           "我希望下一次国会，很可能就此通过相关法规，能对此保持审慎态度。");
    assert(KokoroTtsEngine::preprocess_text("我希望下一次国会——很可能就此通过相关法规——能对此保持审慎态度。", "zh") ==
           "我希望下一次国会，很可能就此通过相关法规，能对此保持审慎态度。");
    assert(KokoroTtsEngine::preprocess_text("多德-弗兰克法案", "zh") == "多德弗兰克法案");
    assert(KokoroTtsEngine::preprocess_text("thirty-year-old AI-powered", "en") == "thirty year old AI powered");
    assert(KokoroTtsEngine::preprocess_text("2024-2026年增长10-20%", "zh") == "二零二四到二零二六年增长十到百分之二十");
    assert(KokoroTtsEngine::preprocess_text("达到2000万", "zh") == "达到二千万");
    assert(KokoroTtsEngine::preprocess_text("-5度，--5", "zh") == "负五度，五");
    assert(KokoroTtsEngine::preprocess_text("-- 这很重要", "zh") == "这很重要");
    assert(KokoroTtsEngine::preprocess_text("２０２６年ＡＩ技术", "auto") == "二零二六年AI技术");

    // Matcha-TTS G2P regression: forbid untrained phantom-word tokens (':', '—', '"', '(', ')', '“', '”'),
    // guarantee every chunk ends with terminal EOS anchor ('.'/'!'/'?'), and verify clause chunking + EN suffix backoff.
    {
        const oi_test::VocabFiles files;
        const std::string tmp_tok = files.dir + "/tokens";
        const std::string tmp_zh = files.dir + "/zh";
        const std::string tmp_en = files.dir + "/en";
        {
            std::ofstream f(tmp_tok);
            f << "  1\n; 2\n: 3\n, 4\n. 5\n! 6\n? 7\n\xE2\x80\x94 8\n\xE2\x80\xA6 9\n"
                 "\" 10\n( 11\n) 12\n\xE2\x80\x9C 13\n\xE2\x80\x9D 14\n"
                 "s 50\nz 55\n\xC9\xAA 75\n\xC5\x8B 79\n"
                 "wo3 100\nxi1 101\nwang4 102\nguo2 103\nhui4 104\n"
                 "duo1 105\nde2 106\nfu2 107\nlan2 108\nke4 109\n"
                 "huan3 120\ncun2 121\nming4 122\nzhong4 123\nlv4 124\n"
                 "shuo1 110\nhao3 111\nde5 112\n";
        }
        {
            std::ofstream f(tmp_zh);
            f << "我 wo3\n希 xi1\n望 wang4\n国 guo2\n会 hui4\n"
                 "多 duo1\n德 de2\n弗 fu2\n兰 lan2\n克 ke4\n"
                 "缓 huan3\n存 cun2\n命中率 ming4 zhong4 lv4\n"
                 "说 shuo1\n好 hao3\n的 de5\n";
        }
        {
            std::ofstream f(tmp_en);
            f << "enhance \xC9\xAA s\n";
        }
        KokoroTtsEngine eng;
        std::string err;
        assert(eng.init_vocab_only_for_test(tmp_tok, tmp_zh, tmp_en, /*matcha_mode=*/true, err));

        // 1. Consecutive dashes, single hyphen, quotes, parens, colon must NEVER emit tokens 3 or 8..14
        const auto chunks1 = eng.text_to_token_chunks(
            "我说：“我希望--多德-弗兰克（国会）——好的”", "zh", 44);
        assert(chunks1.size() == 1);
        assert(!chunks1[0].empty());
        for (int64_t tid : chunks1[0]) {
            assert(tid != 3 && !(tid >= 8 && tid <= 14));
        }
        // Must end with terminal EOS anchor '.' (5) even though input had no trailing period
        assert(chunks1[0].back() == 5);

        // 2. Trailing comma on a clause must be promoted to '.' (5) as Matcha EOS anchor
        const auto chunks2 = eng.text_to_token_chunks("我希望国会，多德弗兰克，", "zh", 44);
        assert(chunks2.size() == 1);
        assert(chunks2[0].back() == 5);

        // Matcha pronunciation override preserves every syllable, including
        // legitimate repetition. The normalized text itself does not change.
        assert(KokoroTtsEngine::preprocess_text("缓存命中率。", "zh") == "缓存命中率。");
        const auto term = eng.text_to_token_chunks("缓存命中率。缓存命中率。", "zh");
        assert(term.size() == 1);
        assert((term[0] == std::vector<int64_t>{120,121,4,122,123,124,5,120,121,4,122,123,124,5}));
        assert((eng.text_to_token_chunks("好好命中率。", "zh")[0] ==
                std::vector<int64_t>{111,111,122,123,124,5}));

        // 3. Multi-clause text exceeding max_inner_tokens splits cleanly on punctuation & anchors every chunk
        const auto chunks3 = eng.text_to_token_chunks(
            "我希望国会多德弗兰克，我希望国会多德弗兰克，我希望国会多德弗兰克，我希望国会多德弗兰克。", "zh", 24);
        assert(chunks3.size() >= 2);
        for (const auto& ch : chunks3) {
            assert(!ch.empty());
            assert(ch.back() == 5 || ch.back() == 6 || ch.back() == 7);
        }

        // 4. English -es suffix backoff on sibilant stem ("enhances" -> enhance + ɪ + z) + space around EN in ZH
        const auto chunks4 = eng.text_to_token_chunks("我说enhances好的。", "zh", 44);
        assert(chunks4.size() == 1);
        // Expected: wo3(100) shuo1(110) space(1) ɪ(75) s(50) ɪ(75) z(55) space(1) hao3(111) de5(112) .(5)
        const std::vector<int64_t> exp4 = {100, 110, 1, 75, 50, 75, 55, 1, 111, 112, 5};
        assert(chunks4[0] == exp4);

        // 5. Pure dash / punct text produces 0 chunks (never crashes or speaks "减")
        assert(eng.text_to_token_chunks("-- —— ...", "zh", 44).empty());
    }

    assert(KokoroTtsEngine::is_supported_lang("zh"));
    assert(KokoroTtsEngine::is_supported_lang("en"));
    assert(!KokoroTtsEngine::is_supported_lang("th"));

    // FlatLexicon compact sorted storage + duplicate override + release
    FlatLexicon lex;
    const int32_t ids1[] = {10, 20};
    const int32_t ids2[] = {30, 40, 50};
    const int32_t ids3[] = {99};
    lex.add_unsorted("world", ids2, 3);
    lex.add_unsorted("hello", ids1, 2);
    lex.add_unsorted("hello", ids3, 1);  // later entry overrides earlier
    lex.finalize();
    assert(lex.size() == 2);
    const uint16_t* found = nullptr;
    size_t found_len = 0;
    assert(lex.find("hello", found, found_len) && found_len == 1 && found[0] == 99);
    assert(lex.find("world", found, found_len) && found_len == 3 && found[2] == 50);
    assert(!lex.find("missing", found, found_len));
    lex.clear();
    assert(lex.empty());

    // Vocos 16kHz 1024-pt ISTFT sanity test: pure bin-32 cosine (500 Hz @ 16kHz)
    {
        constexpr int kBins = 513;
        constexpr int kFrames = 16;
        std::vector<float> mag(static_cast<size_t>(kBins) * kFrames, 0.0f);
        std::vector<float> cx(static_cast<size_t>(kBins) * kFrames, 1.0f);
        std::vector<float> cy(static_cast<size_t>(kBins) * kFrames, 0.0f);
        // Set bin 32 (32 * 16000 / 1024 = 500 Hz) to magnitude 256 -> amplitude ~0.5 in time domain
        for (int t = 0; t < kFrames; ++t) {
            mag[static_cast<size_t>(32) * kFrames + static_cast<size_t>(t)] = 256.0f;
        }
        std::vector<float> pcm;
        KokoroTtsEngine::vocos_istft_1024_hop256(mag.data(), cx.data(), cy.data(), kBins, kFrames, pcm);
        assert(pcm.size() == static_cast<size_t>((kFrames - 1) * 256));
        double sum_sq = 0.0;
        for (float v : pcm) sum_sq += static_cast<double>(v) * v;
        const double rms = std::sqrt(sum_sq / static_cast<double>(pcm.size()));
        assert(rms > 0.44 && rms < 0.50);  // unwindowed bin-32 mag=256 -> amp 0.5*(2/1.5)=0.667 -> rms ~0.471
    }
    std::cout << "[PASS] test_kokoro_tts_preprocess_and_speakers\n";
}

class MockAudioInput final : public AudioInputAdapter {
public:
    AudioRouteStatus query_route_info() override {
        return {"MockMic", true, true};
    }
    bool start_capture(std::function<void(const float* pcm, size_t n)> on_frame) override {
        ++start_calls;
        on_frame_ = std::move(on_frame);
        if (on_start_hook) on_start_hook();
        if (fail_start) return false;
        capturing = true;
        return true;
    }
    bool stop_capture() override {
        ++stop_calls;
        if (fail_stop) return false;
        capturing = false;
        on_frame_ = nullptr;
        return true;
    }
    void cancel_pending_capture() override {
        ++cancel_calls;
    }
    bool record_clip(int, std::function<void(float, float)>, std::vector<float>& out_pcm) override {
        out_pcm.clear();
        return false;
    }

    int start_calls = 0;
    int stop_calls = 0;
    int cancel_calls = 0;
    bool fail_start = false;
    bool fail_stop = false;
    bool capturing = false;
    std::function<void()> on_start_hook;
    std::function<void(const float*, size_t)> on_frame_;
};

void test_core_session_lifecycle_fencing_and_teardown() {
    // 1. TranscriptAssembler propagates record_serial and playback_serial through sentences & held fragments.
    {
        TranscriptAssembler a(500);
        CommitSentenceParams sp;
        sp.card_id = a.allocate_record_id();
        sp.role = SpeakerRole::Other;
        sp.speaker_id = "A";
        sp.lang = "en";
        sp.sentence_text = "Testing serial fencing.";
        sp.sentence_idx = 0;
        sp.should_translate = true;
        sp.run_epoch = 7;
        sp.record_serial = 11;
        sp.capture_serial = 13;
        sp.playback_serial = 17;
        sp.captured_at_ms = 1000;
        const auto sr = a.commit_sentence_to_card(sp);
        assert(sr.utterance.has_value());
        assert(sr.utterance->run_epoch == 7);
        assert(sr.utterance->record_serial == 11);
        assert(sr.utterance->capture_serial == 13);
        assert(sr.utterance->playback_serial == 17);

        std::string merged;
        assert(a.merge_continuation_into_sentence(sp.card_id, 0, "With continuation.", 2.5, 2500, 120, 20, merged));
        assert(merged == "Testing serial fencing. With continuation.");
    }

    InferenceScheduler sched;
    std::vector<SessionEvent> events;
    auto mock_in = std::make_shared<MockAudioInput>();
    CoreSession session(mock_in, nullptr, &sched);

    session.set_event_callback([&](const SessionEvent& ev) {
        events.push_back(ev);
    });

    // 2. Empty clear & undo must NOT emit spurious events or cancel playback.
    assert(session.clear_subtitles_with_undo().empty());
    assert(!session.undo_clear_subtitles());
    assert(events.empty());

    // 3. Pre-start intent cancellation prevents queued start_mic from opening the mic.
    const uint64_t g0 = session.capture_intent_gen();
    session.cancel_pending_capture();
    assert(session.capture_intent_gen() == g0 + 1);
    assert(!session.start_mic_with_intent("s1", g0));
    assert(mock_in->start_calls == 0);
    assert(!session.is_running());

    // 4. Mid-start cancellation closes the freshly opened mic immediately (zero orphan mic leak).
    const uint64_t g1 = session.capture_intent_gen();
    mock_in->on_start_hook = [&]() {
        session.cancel_pending_capture();
    };
    assert(!session.start_mic_with_intent("s1", g1));
    assert(mock_in->start_calls == 1);
    assert(mock_in->stop_calls == 1);
    assert(!mock_in->capturing);
    assert(!session.is_running());
    mock_in->on_start_hook = nullptr;

    // 5. Normal start, load_session_records guard while running, and set_paused(true) failure rollback.
    assert(session.start_mic("s1"));
    assert(session.is_running());
    assert(!session.is_paused());

    SubtitleCard c;
    c.id = 1;
    c.role = SpeakerRole::Other;
    c.original_text = "Should be ignored while running.";
    session.load_session_records({c}, {});
    assert(session.current_subtitles().empty());

    mock_in->fail_stop = true;
    assert(!session.set_paused(true));
    assert(!session.is_paused());  // Must revert paused_ when stop_capture() fails!
    mock_in->fail_stop = false;
    assert(session.set_paused(true));
    assert(session.is_paused());

    auto pausedReplay = std::make_shared<ManualPlayback>();
    session.register_manual(pausedReplay);
    session.run_manual(pausedReplay, "test", "en", "", 1, false);
    assert(pausedReplay->outcome.load() == &playback::paused);
    auto pausedPreview = std::make_shared<ManualPlayback>();
    session.register_manual(pausedPreview);
    assert(!session.replay_text("test", "en", 1));
    assert(!pausedPreview->outcome.load());
    session.run_manual(pausedPreview, "test", "en", "", -1, true);
    assert(pausedPreview->outcome.load() == &playback::missing);

    // Explicit replay may reach synthesis without restarting capture or enabling auto TTS.
    const int starts = mock_in->start_calls;
    SessionConfig replay_cfg;
    replay_cfg.muted = true;
    replay_cfg.allow_replay_while_paused = true;
    session.update_config(replay_cfg);
    auto allowed = std::make_shared<ManualPlayback>();
    session.register_manual(allowed);
    session.run_manual(allowed, "test", "en", "", 1, false);
    assert(allowed->outcome.load() == &playback::missing); // No model in this fixture.
    replay_cfg.thermal_tier = "HOT";
    session.update_config(replay_cfg);
    auto hot = std::make_shared<ManualPlayback>();
    session.register_manual(hot);
    session.run_manual(hot, "test", "en", "", 1, false);
    assert(hot->outcome.load() == &playback::hot);
    assert(session.is_paused() && !mock_in->capturing && mock_in->start_calls == starts);
    session.update_config(SessionConfig{});

    // 6. Mid-resume cancellation must close the resumed mic so it does not leak.
    const int stops_before_resume = mock_in->stop_calls;
    mock_in->on_start_hook = [&]() {
        session.cancel_pending_capture();
    };
    assert(!session.set_paused(false));
    assert(session.is_paused());
    assert(mock_in->stop_calls == stops_before_resume + 1);
    assert(!mock_in->capturing);
    mock_in->on_start_hook = nullptr;

    // 7. Resume & stop cleanly, then load_session_records succeeds.
    assert(session.set_paused(false));
    assert(!session.is_paused());
    assert(session.stop());
    assert(!session.is_running());
    session.load_session_records({c}, {});
    assert(session.current_subtitles().size() == 1);

    // 8. preview_voice must not mutate session config or hang even when no TTS model is loaded.
    SessionConfig cfg;
    cfg.tts_speaker_key = "zf_001";
    session.update_config(cfg);
    assert(!session.preview_voice("zm_009", "zh", "试听一下音色"));

    // 9. Rapid audio ingestion + clear + release_all() / destruction while scheduler tasks run (no UAF/hang).
    const std::vector<float> speech_frame(640, 0.25f);
    const std::vector<float> silence_frame(640, 0.0f);
    for (int iter = 0; iter < 5; ++iter) {
        auto iter_in = std::make_shared<MockAudioInput>();
        auto temp = std::make_unique<CoreSession>(iter_in, nullptr, &sched);
        assert(temp->start_mic("stress"));
        for (int f = 0; f < 15; ++f) temp->push_audio(speech_frame.data(), speech_frame.size());
        for (int f = 0; f < 25; ++f) temp->push_audio(silence_frame.data(), silence_frame.size());
        temp->release_all();
        temp.reset();
    }

    session.release_all();
    sched.shutdown();
    std::cout << "[PASS] test_core_session_lifecycle_fencing_and_teardown\n";
}

void test_long_audio_quality_regressions() {
    // 1. SoftReset extended boundary echoes (#27->#28, #36->#37, #39->#40, #45->#46, #59->#60) + monotonic timestamps
    {
        // 7-word whole-sentence echo (#27 -> #28) must be dropped completely
        SentenceCommitter c(201);
        c.on_partial("They have to have land power in shell to build a data center at all. Next", 10.0);
        const auto s1 = c.on_partial("They have to have land power in shell to build a data center at all. Next point", 11.2);
        assert(s1.committed.size() == 1);
        const auto hint = c.get_soft_reset_hint();
        assert(hint.min_search_sec >= hint.est_boundary_sec - 0.46);
        c.rebase_after_soft_reset(hint.est_boundary_sec - 0.25, s1.committed[0].text);
        const auto fl = c.flush_final("To build a data center at all.", 12.0);
        assert(fl.committed.empty());
    }
    {
        // 5-word whole-sentence echo (#36 -> #37) must be dropped completely
        SentenceCommitter c(202);
        c.on_partial("Do you have access to their client list? Well", 8.0);
        const auto s1 = c.on_partial("Do you have access to their client list? Well that", 9.0);
        assert(s1.committed.size() == 1);
        c.rebase_after_soft_reset(s1.committed[0].end_sec - 0.30, s1.committed[0].text);
        assert(c.flush_final("Access to their client list.", 10.0).committed.empty());
    }
    {
        // Single-word + immediate comma stutter echo (#39 -> #40: "Customers, customers, ...")
        SentenceCommitter c(203);
        c.on_partial("They're not NVIDIA's customers. And", 8.0);
        const auto s1 = c.on_partial("They're not NVIDIA's customers. And so", 9.0);
        assert(s1.committed.size() == 1);
        c.rebase_after_soft_reset(s1.committed[0].end_sec - 0.20, s1.committed[0].text);
        const auto fl = c.flush_final("Customers, customers, and so the challenge is real.", 12.0);
        assert(fl.committed.size() == 1);
        assert(fl.committed[0].text == "and so the challenge is real.");
        assert(fl.committed[0].start_sec >= s1.committed[0].end_sec - 0.001);
    }
    {
        // Unpunctuated multi-word suffix->prefix overlap (#45 -> #46: "Trying to do is trying to say...")
        SentenceCommitter c(204);
        c.on_partial("Isn't that exactly what this new rule is trying to do? What", 8.0);
        const auto s1 = c.on_partial("Isn't that exactly what this new rule is trying to do? What it", 9.0);
        assert(s1.committed.size() == 1);
        c.rebase_after_soft_reset(s1.committed[0].end_sec - 0.20, s1.committed[0].text);
        const auto fl = c.flush_final("Trying to do is trying to say that no we should not allow it.", 12.0);
        assert(fl.committed.size() == 1);
        assert(fl.committed[0].text == "is trying to say that no we should not allow it.");
    }
    {
        // Short acoustically-mangled lead ending with exact distinctive tail token (#59 -> #60: "At the BIS, ...")
        SentenceCommitter c(205);
        c.on_partial("Were you involved in providing this guidance back to BIS? What", 8.0);
        const auto s1 = c.on_partial("Were you involved in providing this guidance back to BIS? What was", 9.0);
        assert(s1.committed.size() == 1);
        c.rebase_after_soft_reset(s1.committed[0].end_sec - 0.20, s1.committed[0].text);
        const auto fl = c.flush_final("At the BIS, what was the testimony about direct access?", 12.0);
        assert(fl.committed.size() == 1);
        assert(fl.committed[0].text == "what was the testimony about direct access?");
    }
    {
        // maxLength valley rewind into already-committed clause (#65 -> #66: "before it becomes a policy," -> "A policy and then...")
        SentenceCommitter c(209);
        c.seed_boundary_echo("The Commerce Department typically shares their policy recommendations before it becomes a policy,");
        assert(c.soft_reset_count() == 0);
        assert(std::abs(c.base_time_sec() - 0.0) < 0.001);
        const auto fl = c.flush_final("A policy and then Mr. Teeter also shared draft directives.", 5.0);
        assert(fl.committed.size() == 1);
        assert(fl.committed[0].text == "and then Mr. Teeter also shared draft directives.");
    }

    // 2. Lagged acoustic boundary estimation (#48 short interjection followed by long next-speaker tail)
    {
        SentenceCommitter c(206);
        c.on_partial("This is a new policy and will be complied with fully. But", 10.0);
        const auto s0 = c.on_partial("This is a new policy and will be complied with fully. But you're", 11.2);
        assert(s0.committed.size() == 1);
        const double b0 = s0.committed[0].end_sec;
        // Simulate WARM lagged hop where 5-word interjection + 13 trailing words appear in a single jump (+6.3s)
        c.on_partial(
            "This is a new policy and will be complied with fully. But you're saying it's impossible. No, I'm not saying it's impossible, I'm saying it is a very real",
            b0 + 6.3
        );
        const auto s1 = c.on_partial(
            "This is a new policy and will be complied with fully. But you're saying it's impossible. No, I'm not saying it's impossible, I'm saying it is a very real challenge",
            b0 + 7.5
        );
        assert(s1.committed.size() == 1);
        assert(s1.committed[0].text == "But you're saying it's impossible.");
        const double dur = s1.committed[0].end_sec - s1.committed[0].start_sec;
        // Must stay close to ~1.75s (pure Speaker A) rather than old 6.3s (75% Speaker B)
        assert(dur >= 1.2 && dur <= 2.4);
    }

    // 3. Long unpunctuated monologue early commit at safe clause comma (EN & ZH), ignoring thousands commas
    {
        SentenceCommitter c(207);
        const std::string long_en =
            "Every time a company builds an artificial intelligence data center with over 1,600 servers in a remote region, "
            "and they also need reliable power transmission lines plus cooling water infrastructure across multiple counties";
        c.on_partial(long_en, 10.0);
        const auto u = c.on_partial(long_en + " before deploying models", 11.2);
        assert(u.committed.size() == 1);
        // Must split at the clause comma before "and they also...", NOT inside "1,600"
        assert(u.committed[0].text ==
               "Every time a company builds an artificial intelligence data center with over 1,600 servers in a remote region,");
        assert(utf8::starts_with(u.uncommitted_text, "and they also need"));

        SentenceCommitter cz(208);
        const std::string long_zh =
            "我们在端侧部署离线同声传译系统时需要同时兼顾语音识别与翻译延迟，并且还要在长时间发热降频的情况下保持稳定的显存和算力预算";
        cz.on_partial(long_zh, 9.0);
        const auto uz = cz.on_partial(long_zh + "以保证用户体验", 10.2);
        assert(uz.committed.size() == 1);
        assert(uz.committed[0].text == "我们在端侧部署离线同声传译系统时需要同时兼顾语音识别与翻译延迟，");
    }

    // 4. Active cross-talk split adds 350ms overlap to right turn while preserving monotonic start_ms;
    //    silence-valley split keeps 0ms overlap.
    {
        auto mock_extract = [](const float* pcm, size_t n) -> SpeakerExtractOut {
            double sum = 0.0;
            size_t active = 0;
            for (size_t i = 0; i < n; ++i) {
                sum += pcm[i];
                if (std::abs(pcm[i]) > 0.05f) ++active;
            }
            const float mean = n > 0 ? static_cast<float>(sum / static_cast<double>(n)) : 0.0f;
            const float clean_sec = static_cast<float>(active) / 16000.0f;
            std::vector<float> emb = (mean >= 0.0f) ? std::vector<float>{1, 0, 0, 0} : std::vector<float>{0, 1, 0, 0};
            return {emb, clean_sec, false, active >= 1600};
        };
        SpeakerClusterer clusterer;
        // Continuous active cross-talk: NO silence valley between A (+0.2f) and B (-0.2f)
        std::vector<float> crosstalk(96000, 0.2f);
        std::fill(crosstalk.begin() + 48000, crosstalk.end(), -0.2f);
        SpeakerSegmentSlice seg;
        seg.segment_id = 30;
        seg.start_ms = 5000;
        seg.end_ms = 11000;
        seg.samples = crosstalk;
        seg.cause = "maxLength";
        const auto parts = SpeakerSwitchAnalyzer::split_by_speaker_change(true, clusterer, seg, mock_extract);
        assert(parts.size() == 2);
        assert(parts[0].overlap_prefix_samples == 0);
        assert(parts[1].overlap_prefix_samples == 5600);  // 350ms cross-talk protection
        assert(parts[0].samples.size() + parts[1].samples.size() == crosstalk.size() + 5600);
        assert(parts[1].start_ms == parts[0].end_ms);     // strictly monotonic reported start_ms
        assert(parts[1].end_ms == seg.end_ms);
    }

    // 5. TranscriptAssembler adjacent card insertion after prev_card_id when a newer live card already exists
    {
        TranscriptAssembler asm_test(0);
        const int64_t card70 = asm_test.allocate_record_id();
        const int64_t card71 = asm_test.allocate_record_id();
        CommitSentenceParams p70;
        p70.card_id = card70; p70.role = SpeakerRole::Other; p70.speaker_id = "B"; p70.lang = "en";
        p70.sentence_text = "First speaker turn."; p70.sentence_idx = 0; p70.should_translate = false;
        asm_test.commit_sentence_to_card(p70);

        // Next segment (card71) starts live preview before card70 finishes finalizing
        assert(asm_test.upsert_live_tail(card71, "Next segment already streaming", "en", 2000, true));
        assert(asm_test.subtitles().size() == 2);
        assert(asm_test.subtitles()[0].id == card70 && asm_test.subtitles()[1].id == card71);

        // Now card70 finalizes and splits a new card72 (speaker switch) with prev_card_id = card70
        const int64_t card72 = asm_test.allocate_record_id();
        CommitSentenceParams p72;
        p72.card_id = card72; p72.is_new_card = true; p72.prev_card_id = card70;
        p72.role = SpeakerRole::Other; p72.speaker_id = "A"; p72.lang = "en";
        p72.sentence_text = "Interrupted second speaker."; p72.sentence_idx = 1; p72.should_translate = false;
        asm_test.commit_sentence_to_card(p72);

        // card72 MUST appear between card70 and card71 (chronological order), not pushed after card71!
        assert(asm_test.subtitles().size() == 3);
        assert(asm_test.subtitles()[0].id == card70);
        assert(asm_test.subtitles()[1].id == card72);
        assert(asm_test.subtitles()[2].id == card71);
    }

    // 6. Centroid-reinforcement guard: an unsplit ambiguous/noisy embedding must not create a phantom cluster
    {
        SpeakerClusterer cl;
        const auto a = cl.assign_other_speaker(1, {1, 0, 0, 0}, 2.0f, 0.0f, false, true);
        const auto b = cl.assign_other_speaker(2, {0, 1, 0, 0}, 2.0f, 0.0f, false, true);
        assert(a.speaker_id == "A" && b.speaker_id == "B" && cl.speaker_count() == 2);
        // Noisy cross-talk embedding orthogonal to A & B: must fail classify >= 0.56 guard so no phantom C is created
        const std::vector<float> noisy = {0.2f, 0.2f, 0.95f, 0.0f};
        const ClusterMatchProbe p = cl.classify_embedding(noisy);
        assert(!(p.speaker_id == "A" && p.best_sim >= 0.56f));
        assert(cl.speaker_count() == 2);
    }

    std::cout << "[PASS] test_long_audio_quality_regressions\n";
}

void test_slow_speech_continuity_and_pipelined_tts_primitives() {
    // 1. Syntax-aware incomplete tail detector (EN + ZH)
    assert(!SentenceCommitter::is_tail_syntactically_incomplete(""));
    assert(!SentenceCommitter::is_tail_syntactically_incomplete("That is completely true."));
    assert(!SentenceCommitter::is_tail_syntactically_incomplete("好的，我明白了。"));
    assert(!SentenceCommitter::is_tail_syntactically_incomplete("Do you agree?"));
    assert(SentenceCommitter::is_tail_syntactically_incomplete("One other point I wanted to raise is,"));
    assert(SentenceCommitter::is_tail_syntactically_incomplete("You're not aware that he shared this information with."));
    assert(SentenceCommitter::is_tail_syntactically_incomplete("Well, you've said in the past that."));
    assert(SentenceCommitter::is_tail_syntactically_incomplete("What I said is we vet them for several things. One."));
    assert(SentenceCommitter::is_tail_syntactically_incomplete("We are currently evaluating"));
    assert(SentenceCommitter::is_tail_syntactically_incomplete("我们正在深入研究的"));
    assert(SentenceCommitter::is_tail_syntactically_incomplete("而且因为"));
    assert(SentenceCommitter::is_tail_syntactically_incomplete("第一点，我们认为，"));

    // 2. Adaptive VAD silence grace: slow speaker pauses 1.75s mid-sentence -> MUST NOT cut;
    //    once sentence completes (grace = 0.0f), ends cleanly at 1.15s (fast dialog unaffected).
    {
        VadEndpoint ep;
        ep.set_preset(VadPresetConfig::from_id("BALANCED"));
        std::vector<float> voice(640, 0.08f);
        std::vector<float> silence(640, 0.0f);

        bool started = false;
        for (int i = 0; i < 25; ++i) {  // 1.0s speech
            auto t = ep.accept_endpoint_frame(voice.data(), voice.size(), false, 1.15f);
            if (t.started) started = true;
            assert(!t.ended);
        }
        assert(started);
        // 1.76s mid-sentence thinking pause with incomplete-tail grace (1.15 + 1.15 = 2.30s)
        for (int i = 0; i < 44; ++i) {
            auto t = ep.accept_endpoint_frame(silence.data(), silence.size(), false, 1.15f);
            assert(!t.ended);
        }
        // Speaker resumes!
        for (int i = 0; i < 25; ++i) {
            auto t = ep.accept_endpoint_frame(voice.data(), voice.size(), false, 1.15f);
            assert(!t.ended);
        }
        // Now sentence is syntactically complete (grace = 0.0f): must end within 1.20s
        bool ended = false;
        for (int i = 0; i < 31; ++i) {
            auto t = ep.accept_endpoint_frame(silence.data(), silence.size(), false, 0.0f);
            if (t.ended) {
                ended = true;
                assert(t.end_cause == "silence");
                break;
            }
        }
        assert(ended);
    }

    // 3. Synchronized SoftReset + VadEndpoint::consume_committed_prefix prevents maxLength cuts
    //    across 60 seconds of continuous non-stop monologue!
    {
        VadEndpoint ep;
        ep.set_preset(VadPresetConfig::from_id("BALANCED"));
        std::vector<float> voice(640, 0.08f);
        int64_t win_ver = 0;
        for (int step = 0; step < 1500; ++step) {  // 60.0s @ 40ms
            auto t = ep.accept_endpoint_frame(voice.data(), voice.size(), false, 0.0f);
            if (step == 0) {
                assert(t.started);
                win_ver = ep.window_version();
            }
            assert(!t.ended);  // ZERO maxLength hard chops across 60s continuous speech!
            if (step > 0 && step % 250 == 0) {  // Every 10.0s simulate SoftReset shedding 8.0s
                assert(!ep.consume_committed_prefix(win_ver + 99, 128000));  // Wrong version rejected
                assert(ep.consume_committed_prefix(win_ver, 128000));
            }
        }
        assert(ep.peek_ring_copy().size() <= 320000);  // Ring stays bounded (<= 20s)
    }

    // 4. Medium-long 24-word sentence with subordinate commas must NOT be prematurely chopped;
    //    rate-adaptive acoustic boundary estimation stays accurate on slow speech (0.60s/word).
    {
        SentenceCommitter sc(301);
        const std::string med_long =
            "When we have gathered in terms of the national security side, and there are real concerns raised about Alibaba,";
        sc.on_partial(med_long, 10.0);
        const auto u1 = sc.on_partial(med_long + " do you keep track of those partners", 12.0);
        assert(u1.committed.empty());  // Must NOT chop subordinate clause at comma!

        // Slow speech (0.60s/word): 10-word sentence ends around t=6.0s, followed by 5 slow words (6.0-9.0s)
        SentenceCommitter slow(302);
        slow.on_partial("We have to make sure they can run data centers. We also need", 7.8);
        const auto us = slow.on_partial("We have to make sure they can run data centers. We also need reliable power", 9.0);
        assert(us.committed.size() == 1);
        assert(slow.last_commit_was_terminal());
        // True boundary is ~6.0s (proportional 9.0 * 10/15 = 6.0s), NOT 9.0 - 5*0.28 = 7.6s!
        assert(us.committed[0].end_sec >= 5.0 && us.committed[0].end_sec <= 6.8);
    }

    // 5. TranscriptAssembler same-speaker card continuation & unclosed-sentence merge + monotonic idx
    {
        TranscriptAssembler ta(0);
        const int64_t card_a = ta.allocate_record_id();
        CommitSentenceParams p1;
        p1.card_id = card_a; p1.role = SpeakerRole::Other; p1.speaker_id = "B"; p1.lang = "en";
        p1.sentence_text = "You're not aware that he shared this information with.";
        p1.sentence_idx = 0; p1.should_translate = true; p1.start_sec = 1.0; p1.end_sec = 4.0;
        const auto r1 = ta.commit_sentence_to_card(p1);
        assert(r1.utterance.has_value());
        assert(ta.is_card_at_tail(card_a));

        std::string merged;
        assert(ta.merge_continuation_into_sentence(
            card_a, r1.utterance->sentence_idx, "Chinese companies.", 6.0, 6000, 120, 40, merged
        ));
        assert(merged == "You're not aware that he shared this information with Chinese companies.");
        assert(ta.subtitles().size() == 1);
        assert(ta.subtitles()[0].original_text == merged);

        // Resumed segment commits sentence_idx=0 into same card_a -> must get unique monotonic idx=1!
        CommitSentenceParams p2;
        p2.card_id = card_a; p2.role = SpeakerRole::Other; p2.speaker_id = "B"; p2.lang = "en";
        p2.sentence_text = "Did you direct him to do that?";
        p2.sentence_idx = 0; p2.should_translate = true;
        const auto r2 = ta.commit_sentence_to_card(p2);
        assert(r2.utterance.has_value());
        assert(r2.utterance->sentence_idx == 1);
        assert(ta.subtitles()[0].sentences.size() == 2);

        // Translating sentence 1 must NOT overwrite sentence 0!
        TranslationChunk tc0;
        tc0.utterance_id = r1.utterance->utterance_id; tc0.record_id = card_a;
        tc0.sentence_idx = r1.utterance->sentence_idx; tc0.text = "你不知道他分享给了中国公司。"; tc0.final = true;
        assert(ta.apply_translation_chunk(tc0, 7000));

        TranslationChunk tc1;
        tc1.utterance_id = r2.utterance->utterance_id; tc1.record_id = card_a;
        tc1.sentence_idx = r2.utterance->sentence_idx; tc1.text = "你指使他这么做的吗？"; tc1.final = true;
        assert(ta.apply_translation_chunk(tc1, 8000));

        assert(ta.subtitles()[0].sentences[0].translation == "你不知道他分享给了中国公司。");
        assert(ta.subtitles()[0].sentences[1].translation == "你指使他这么做的吗？");

        // 6. Anti-fragmentation regressions:
        //    (a) Strict dangling words ("with.", "to.") must NOT split mid-stream, while valid
        //        finite-verb sentence endings ("...where those data centers and clouds are.") MUST commit!
        SentenceCommitter sc_dang(401);
        sc_dang.on_partial("You are not aware that he shared this information with. Chinese", 4.0);
        const auto ud = sc_dang.on_partial("You are not aware that he shared this information with. Chinese companies", 5.5);
        assert(ud.committed.empty());

        SentenceCommitter sc_verb(404);
        sc_verb.on_partial("These devices could be enabled depending upon where those data centers and clouds are. I think", 10.0);
        const auto uv = sc_verb.on_partial("These devices could be enabled depending upon where those data centers and clouds are. I think you", 12.0);
        assert(uv.committed.size() == 1);
        assert(uv.committed[0].text == "These devices could be enabled depending upon where those data centers and clouds are.");

        //    (b) Correlative "not just ..., but ..." must NOT be severed by comma guard
        SentenceCommitter sc_corr(402);
        const std::string corr =
            "Two, that you frame this properly, as what Senator Kramer just said, and Senator Banks just said, "
            "that we are in an existential competition with China, not just on AI, but on so many aspects of what makes humanity function";
        sc_corr.on_partial(corr, 12.0);
        const auto uc = sc_corr.on_partial(corr + " today", 13.5);
        assert(uc.committed.empty());

        // Separate question and reply before computing sentence speaker embeddings.
        SentenceCommitter turns(402);
        const auto qa = turns.flush_final("Is that correct? My lawyer gave me that advice.", 4.0);
        assert(qa.committed.size() == 2);
        assert(qa.committed.front().text == "Is that correct?");
        assert(qa.committed.back().text == "My lawyer gave me that advice.");
        // Closing an in-flight stream can return the whole transcript again.
        // Keep the complete reply exactly once after an already committed question.
        SentenceCommitter late(408);
        const std::string question = "Did you receive the advice from your lawyer?";
        const std::string answer = "My lawyer gave me that advice, ma'am.";
        late.on_partial(question + " My lawyer.", 3.0);
        const auto pending = late.on_partial(question + " " + answer, 4.2);
        assert(pending.committed.size() == 1 && pending.committed.front().text == question);
        const auto final_reply = late.flush_final(question + " " + answer + " Let us move on to the next item.", 7.0);
        assert(final_reply.committed.size() == 2);
        assert(final_reply.committed.front().text == answer);
        assert(final_reply.committed.back().text == "Let us move on to the next item.");
        // A VAD endpoint closes an unfinished turn without punctuation.
        SentenceCommitter interrupted(403);
        const auto fragment = interrupted.flush_final("And so at this point", 2.4);
        assert(fragment.committed.size() == 1);
        assert(fragment.committed.front().text == "And so at this point");
        SentenceCommitter short_reply(405);
        const auto reply = short_reply.flush_final("Do you agree? No. Why?", 2.5);
        assert(reply.committed.size() == 3);
        SentenceCommitter number(407);
        assert(number.flush_final("Please check the invoice No. 12 before sending it.", 3.0).committed.size() == 1);
        SentenceCommitter zh_turns(406);
        assert(zh_turns.flush_final(u8"同意吗？同意。", 2.5).committed.size() == 2);

        //    (c) flush_final coalesces short adjacent fragments into one cohesive sentence
        SentenceCommitter sc_fin(403);
        const auto uf = sc_fin.flush_final(
            "I think selling your technology to China allows them to compete with us. Not the other way around.", 4.8
        );
        assert(uf.committed.size() == 1);

        //    (d) merge_continuation_into_sentence deduplicates repeated bridge word ("That." + "That you...")
        TranscriptAssembler ta_dedup(0);
        const int64_t cid = ta_dedup.allocate_record_id();
        CommitSentenceParams dp;
        dp.card_id = cid; dp.role = SpeakerRole::Other; dp.speaker_id = "C"; dp.lang = "en";
        dp.sentence_text = "To ensure two things. That.";
        dp.sentence_idx = 0; dp.should_translate = true; dp.start_sec = 0.0; dp.end_sec = 2.5;
        const auto dr = ta_dedup.commit_sentence_to_card(dp);
        assert(dr.utterance.has_value());
        std::string dedup_merged;
        assert(ta_dedup.merge_continuation_into_sentence(
            cid, dr.utterance->sentence_idx, "That you never put security in jeopardy.", 8.0, 8000, 100, 30, dedup_merged
        ));
        assert(dedup_merged == "To ensure two things. That you never put security in jeopardy.");
    }

    std::cout << "[PASS] test_slow_speech_continuity_and_pipelined_tts_primitives\n";
}

}  // namespace

struct ManualSink : AudioOutputAdapter {
    int frames = 0;
    std::atomic<int> aborts{0};
    bool hold = false;
    std::promise<void> draining, cancelled;
    int64_t start_stream(int, float, bool) override { return 1; }
    void push_pcm_int16(int64_t, const int16_t*, size_t n) override { frames += static_cast<int>(n); }
    bool end_and_wait_drain(int64_t) override {
        if (!hold) return frames > 0;
        draining.set_value();
        assert(cancelled.get_future().wait_for(std::chrono::seconds(20)) == std::future_status::ready);
        return false;
    }
    void abort_all() override {
        ++aborts;
        if (hold) {
            hold = false;
            cancelled.set_value();
        }
    }
};

// Hold the lock needed by the next phase so the competing operation
// runs after the state change but before cancellation or ASR scheduling.
namespace offline_ai {
struct CoreSessionPlaybackTest {
    static void keep_unidentified_reply_separate() {
        CoreSession session;
        session.running_ = true;
        session.config_.target_lang_code = "zh";
        auto live = std::make_shared<CoreSession::LiveUtteranceState>();
        live->run_epoch = session.run_epoch_;
        live->record_serial = session.record_serial_;
        live->item_id = session.assembler_.allocate_record_id();
        const SpeakerAnalysis known{1, {1, 0}, std::nullopt, 2.0f, 0, false};
        const SpeakerAnalysis reply{1, {0, 1}, std::nullopt, 0.7f, 0, true};
        auto say = [&](int idx, const std::string& text, const SpeakerAnalysis& a) {
            std::vector<float> pcm(16000, 0.15f);
            std::fill_n(pcm.begin(), 4800, 0.f);
            session.dispatch_committed_sentence(live, {1, idx, text, idx * 2., idx * 2. + 2.},
                pcm, 0, pcm.size(), "en", LanguageBasis::Model, 0, "", false, "silence", a);
            session.wait_for_all_tasks_idle();
        };
        say(0, "Did you attend?", known);
        say(1, "No.", reply);
        say(2, "Thank you.", known);
        const auto& cards = session.assembler_.subtitles();
        assert(cards.size() == 3);
        assert(cards[0].speaker_id == "A" && cards[2].speaker_id == "A");
        assert(cards[1].speaker_id.empty() && cards[1].sentences.front().speaker_id.empty());
        session.running_ = false;
    }

    static void finish_with_full_queue() {
        for (int frames : {1, 10}) {
            CoreSession s;
            s.start_mic("eof");
            const std::vector<float> sound(640, .1f), quiet(640, 0.f);
            // With no ASR worker, six completed utterances remain queued.
            for (int i = 0; i < 6; ++i) {
                for (int j = 0; j < 20; ++j) s.push_audio(sound.data(), sound.size());
                for (int j = 0; j < 150 && s.active_utt_; ++j) s.push_audio(quiet.data(), quiet.size());
            }
            assert(s.segment_queue_.size() == 6);
            for (int i = 0; i < frames; ++i) s.push_audio(sound.data(), sound.size());
            s.finish_input();
            assert(s.segment_queue_.size() == (frames == 1 ? 6u : 7u));
            int id = 1;
            for (const auto& item : s.segment_queue_) {
                assert(item.segment && item.segment->segment_id == id++);
            }
            s.stop();
        }
    }

    static void mixed_language_routing() {
        for (bool manual : {false, true}) {
            CoreSession s;
            s.start_mic("dialogue");
            s.config_.target_lang_code = "zh";
            s.core_init_in_flight_ = true;  // inspect MT requests before any model runs
            auto live = std::make_shared<CoreSession::LiveUtteranceState>();
            live->run_epoch = s.run_epoch_;
            live->record_serial = s.record_serial_;
            live->item_id = s.assembler_.allocate_record_id();
            live->locked_lang = manual ? "zh" : "auto";
            const auto parts = live->committer.flush_final(u8"你准备好了吗？Yes, I am ready.", 5);
            assert(parts.committed.size() == 2);
            for (const auto& line : parts.committed)
                s.dispatch_committed_sentence(live, line, {}, 0, 0, "zh",
                    manual ? LanguageBasis::Manual : LanguageBasis::Model, 0, "", false, "silence");
            const auto cards = s.current_subtitles();
            assert(cards.size() == 2 && cards.front().role == SpeakerRole::Self);
            assert(s.deferred_mt_queue_.size() == (manual ? 0u : 1u));
            if (!manual) {
                assert(cards.back().role == SpeakerRole::Other && cards.back().detected_lang == "en");
                assert(s.deferred_mt_queue_.front().source_lang == "en");
                assert(s.deferred_mt_queue_.front().text == "Yes, I am ready.");
            }
            s.core_init_in_flight_ = false;
            s.stop();
        }
    }

    static void finish_without_silence() {
        CoreSession session;
        session.running_ = true;
        const std::vector<float> frame(640, 0.2f);
        for (int i = 0; i < 25; ++i) session.push_audio(frame.data(), frame.size());
        assert(session.active_utt_);
        const auto capture = session.capture_serial_;
        session.finish_input();
        session.finish_input();
        // Without an ASR worker we can inspect exactly what was enqueued.
        assert(!session.active_utt_ && session.capture_serial_ == capture);
        assert(session.segment_queue_.size() == 1);
        const auto& last = session.segment_queue_.front();
        assert(last.segment && last.segment->cause == "finish");
        assert(last.segment->samples.size() == 25 * frame.size());
        assert(last.live && last.live->ended);
        session.segment_queue_.clear();
        session.running_ = false;
    }

    template<class Predicate>
    static void await(Predicate ready) {
        auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
        while (!ready()) {
            assert(std::chrono::steady_clock::now() < deadline);
            std::this_thread::yield();
        }
    }

    static void release(const PlaybackOutcome& fallback) {
        CoreSession session;
        auto request = std::make_shared<ManualPlayback>();
        session.register_manual(request);
        std::unique_lock<std::mutex> transition(session.playback_transition_mu_);
        auto releasing = std::async(std::launch::async, [&] { session.release_all(); });
        await([&] {
            std::lock_guard<std::mutex> state(session.state_mu_);
            return session.releasing_;
        });
        request->finish(fallback);
        transition.unlock();
        releasing.get();
        assert(request->outcome.load() == &playback::released);
    }

    static void synthesis(const PlaybackOutcome& competing, bool error, bool cancel_first) {
        CoreSession session;
        auto request = std::make_shared<ManualPlayback>();
        KokoroTtsResult result;
        if (error) result.error = "test failure";
        if (cancel_first) request->finish(competing);
        std::unique_lock<std::mutex> state(session.state_mu_);
        session.tts_synth_in_flight_ = true;
        auto worker = std::async(std::launch::async, [&] {
            session.finish_synthesis(request, result, false);
        });
        await([&] { return !session.tts_synth_in_flight_.load(); });
        request->finish(competing);
        state.unlock();
        worker.get();
        assert(request->outcome.load() == (cancel_first ? &competing :
               error ? &playback::synthesis : &playback::silent));
    }

    static void partial_timing() {
        CoreSession session;
        CoreSession::LiveUtteranceState live{};
        assert(session.current_partial_hop_samples_locked(live) == 16000);
        live.steps_completed = 1;
        live.pushed_samples = 16320;
        assert(session.current_partial_hop_samples_locked(live) == 16000);
        live.pushed_samples = 32000;
        assert(session.current_partial_hop_samples_locked(live) == 32000);
        session.mt_in_flight_ = 1;
        live.steps_completed = 0;
        assert(session.current_partial_hop_samples_locked(live) == 32000);
        session.mt_in_flight_ = 0;
    }

    static void delayed_speech() {
        CoreSession session;
        session.running_ = true;
        session.config_.muted = false;
        // An unavailable model marks each accepted item as deferred. No
        // inference or wall-clock sleep is needed to exercise queue expiry.
        auto enqueue = [&](int id, int64_t serial) {
            auto deferred = std::make_shared<std::atomic<bool>>(false);
            session.tts_queue_.push_back({session.run_epoch_, session.record_serial_, session.capture_serial_,
                serial, id, 1, "测试", "zh", deferred});
            return deferred;
        };
        auto stale = enqueue(1, session.playback_serial_ - 1);
        auto old = enqueue(2, session.playback_serial_);
        auto next = enqueue(3, session.playback_serial_);
        session.drain_tts_queue();
        assert(!stale->load() && old->load() && next->load());
        session.running_ = false;
    }

    static void invalid_calls() {
        auto sink = std::make_shared<ManualSink>();
        CoreSession session(nullptr, sink);
        for (bool hot : {false, true}) {
            if (hot) session.set_thermal_tier("HOT");
            auto current = std::make_shared<ManualPlayback>();
            session.register_manual(current);
            session.tts_queue_.emplace_back();
            const auto serial = session.playback_serial_;
            const auto aborts = sink->aborts.load();
            assert(!session.replay_text(" ", "zh", 1));
            assert(!session.preview_voice("", "en", ""));
            assert(!session.replay_text("test", "xx", 1));
            assert(!session.preview_voice("", "xx", "test"));
            if (hot) {
                assert(!session.replay_text("test", "en", 1));
                assert(!session.preview_voice("", "en", "test"));
            }
            assert(!current->outcome.load() && session.manual_request_ == current);
            assert(session.playback_serial_ == serial && session.tts_queue_.size() == 1);
            assert(sink->aborts == aborts);
        }
    }
};
}  // namespace offline_ai

static void test_manual_results() {
    CoreSessionPlaybackTest::release(playback::unexpected);
    CoreSessionPlaybackTest::release(playback::model);
    for (auto cause : {&playback::stopped, &playback::replaced, &playback::released}) {
        CoreSessionPlaybackTest::synthesis(*cause, true, false);
        CoreSessionPlaybackTest::synthesis(*cause, false, false);
        CoreSessionPlaybackTest::synthesis(*cause, true, true);
    }
    CoreSessionPlaybackTest::keep_unidentified_reply_separate();
    CoreSessionPlaybackTest::finish_without_silence();
    CoreSessionPlaybackTest::finish_with_full_queue();
    CoreSessionPlaybackTest::mixed_language_routing();
    CoreSessionPlaybackTest::partial_timing();
    CoreSessionPlaybackTest::delayed_speech();
    CoreSessionPlaybackTest::invalid_calls();
    auto sink = std::make_shared<ManualSink>();
    CoreSession session(nullptr, sink);
    auto submit = [&] {
        auto r = std::make_shared<ManualPlayback>();
        session.register_manual(r);
        return r;
    };
    auto play = [&](const ManualRequest& r, std::string text, bool preview = false) {
        session.run_manual(r, text, "zh", "", 1, preview);
        return r->outcome.load();
    };
    auto first = submit(), second = submit(), latest = submit();
    assert(first->id != second->id && second->id != latest->id);
    assert(play(second, "test", true) == &playback::replaced);
    assert(play(first, "test") == &playback::replaced);
    session.cancel_playback();
    assert(play(latest, "test") == &playback::stopped);
    assert(play(submit(), "") == &playback::empty);
    auto unsupported = submit();
    session.run_manual(unsupported, "test", "xx", "", 1, false);
    assert(unsupported->outcome.load() == &playback::language);
    assert(play(submit(), "test") == &playback::model);
    session.set_thermal_tier("HOT");
    assert(play(submit(), "test") == &playback::hot);
    session.set_thermal_tier("NORMAL");
    auto pending = submit();
    session.release_all();
    assert(play(pending, "test") == &playback::released);
    CoreSession silent;
    auto r = std::make_shared<ManualPlayback>();
    silent.register_manual(r);
    silent.run_manual(r, "test", "en", "", 1, false);
    assert(r->outcome.load() == &playback::missing);

    if (const char* dir = std::getenv("OI_MATCHA_DIR")) {
        const std::string path = std::string(dir) + "/";
        TtsModelConfig cfg{path+"model-steps-3.onnx", path+"vocos-16khz-univ.onnx", path+"tokens.txt",
                           path+"lexicon.txt", path+"lexicon-us-en.txt", 2};
        assert(session.init_tts_model(cfg).tts_ready);
        assert(play(submit(), "你好") == &playback::drained && sink->frames > 0);
        assert(play(submit(), "🫧") == &playback::synthesis);
        assert(play(submit(), "你好", true) == &playback::drained);
        auto replay = submit();
        sink->hold = true;
        auto running = std::async(std::launch::async, [&] { return play(replay, "你好"); });
        assert(sink->draining.get_future().wait_for(std::chrono::seconds(20)) == std::future_status::ready);
        assert(!session.preview_voice("", "zh", ""));
        assert(!session.replay_text("test", "xx", 1));
        assert(!replay->outcome.load() && sink->hold);
        auto preview = submit();
        assert(running.get() == &playback::replaced);
        assert(play(preview, "你好", true) == &playback::drained);
        assert(session.replay_text("你好", "zh", 1));
        assert(!session.preview_voice("", "zh", "🫧"));

        auto active = submit();
        sink->draining = std::promise<void>{};
        sink->cancelled = std::promise<void>{};
        sink->hold = true;
        auto listening = std::async(std::launch::async, [&] { return play(active, "你好", true); });
        assert(sink->draining.get_future().wait_for(std::chrono::seconds(20)) == std::future_status::ready);
        session.release_all();
        assert(listening.get() == &playback::released);
        session.release_all();
        assert(active->outcome.load() == &playback::released);
        std::cout << "[PASS] Matcha replay, no G2P tokens, preview recovery" << std::endl;
    }
}

int main() {
    static_assert(offline_ai::supports_kleidi(0x101780, 0x6000));
    for (int bit : {7, 8, 9, 10, 12, 20}) {
        assert(!offline_ai::supports_kleidi(0x101780 ^ (1UL << bit), 0x6000));
    }
    assert(!offline_ai::supports_kleidi(0x101780, 0x2000));
    assert(!offline_ai::supports_kleidi(0x101780, 0x4000));
    test_manual_results();
    test_self_multi_anchor_and_gray_zone();
    test_speaker_clusterer_fast_gating_and_ahc_merge();
    test_same_speaker_continuation_and_hymt_prompt();
    test_text_lid_clause_splitter_and_normalizer();
    test_vad_endpoint_and_pcm_wav_decode();
    test_campp_sliding_window_and_sentence_split();
    test_question_voice_sample();
    test_partial_hop_after_reset();
    test_sentence_committer_guards_and_soft_reset();
    test_keep_real_replies();
    test_transcript_assembler_hold_live_and_sentences();
    test_core_session_state_undo_and_json();
    test_speech_tempo();
    test_kokoro_tts_preprocess_and_speakers();
    test_core_session_lifecycle_fencing_and_teardown();
    test_long_audio_quality_regressions();
    test_slow_speech_continuity_and_pipelined_tts_primitives();
    std::cout << "ALL CORE-LOGIC C++17 UNIT TESTS PASSED (14/14 SUITES)\n";
    return 0;
}
