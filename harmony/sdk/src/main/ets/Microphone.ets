import { fileIo, hash } from '@kit.CoreFileKit';
import nativeAi, { NativeCoreModelConfig, NativeSessionConfig, NativeTtsModelConfig } from 'liboffline_ai_napi.so';

export class Microphone {
  private handle: number;

  constructor(onEvent: (type: string, json: string) => void) {
    this.handle = nativeAi.coreSessionCreate(onEvent);
  }

  private async validDecoder(path: string, bytes: number, digest: string): Promise<boolean> {
    try {
      return (await fileIo.stat(path)).size === bytes && (await hash.hash(path, 'sha256')).toLowerCase() === digest;
    } catch (_err) { return false; }
  }

  async load(root: string, speak: boolean = true): Promise<boolean> {
    const prefix = root + '/qwen3-asr-0.6b/qwen3-asr-0.6b-';
    const q4 = prefix + 'q4_k_m.gguf';
    const q8 = prefix + 'q8_0.gguf';
    let decoder = '';
    if (await this.validDecoder(q4, 396701184, 'c4917d4e1895577139f7414dfff8b85175d6e30927494115f1855d7d7f2c3000')) decoder = q4;
    else if (await this.validDecoder(q8, 639443456, '1a702a136edc769f20f56376f4c1aac0597e56b8518d6644bd700bad27ea45e7')) decoder = q8;
    else return false;
    const core: NativeCoreModelConfig = {
      vadOnnxPath: root + '/silero-vad-v5/silero_vad.onnx',
      asrEncoderOnnxPath: root + '/qwen3-asr-0.6b/qwen3_asr_encoder.int8.onnx',
      asrLlmGgufPath: decoder,
      translatorGgufPath: root + '/hy-mt3-1.8b/Hy-MT3-1.8B-Q4_K_M.gguf',
      camppOnnxPath: root + '/campp/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx',
      asrEncoderOmcPath: '', asrEncoderCacheDir: '', camppOmcPath: '', camppCacheDir: '',
      asrDecodeThreads: 2, asrPrefillThreads: 4, translatorDecodeThreads: 2, translatorPrefillThreads: 4, translatorCtxLen: 768
    };
    const state = await nativeAi.coreSessionInitCoreAsync(this.handle, core);
    if (!state.vadReady || !state.asrReady || !state.translatorReady || !state.speakerReady) {
      return false;
    }
    this.speak = speak;
    if (!speak) {
      return true;
    }
    const path = root + '/matcha-zh-en/';
    const voice: NativeTtsModelConfig = {
      kokoroOnnxPath: path + 'model-steps-3.onnx', kokoroVoicesPath: path + 'vocos-16khz-univ.onnx',
      kokoroTokensPath: path + 'tokens.txt', kokoroLexiconZhPath: path + 'lexicon.txt',
      kokoroLexiconEnPath: path + 'lexicon-us-en.txt', kokoroThreads: 4
    };
    return (await nativeAi.coreSessionInitTtsAsync(this.handle, voice)).ttsReady;
  }

  private speak: boolean = false;

  enrollPcm(samples: Float32Array): Promise<boolean> {
    return nativeAi.coreSessionEnrollPcmAsync(this.handle, samples);
  }

  cancelPendingCapture(): void {
    nativeAi.coreSessionCancelPendingCapture(this.handle);
  }

  async enroll(): Promise<boolean> {
    const result = await nativeAi.coreSessionEnrollVoiceprintAsync(this.handle, 5000,
      (_progress: number, _rms: number): void => {});
    return result.ok;
  }

  start(target: string = 'zh', filterSelf: boolean = true): Promise<boolean> {
    const config: NativeSessionConfig = {
      targetLangCode: target, lockedSourceLang: 'auto', hotwordsCsv: '', vadPresetId: 'BALANCED',
      sensitivityId: 'STANDARD', speechSpeedRate: 1.05, ttsSpeakerKey: 'vivian', muted: !this.speak,
      voiceprintEnabled: filterSelf, multiSpeakerEnabled: true, thermalTier: 'NORMAL', uiPreviewSuppressed: false
    };
    nativeAi.coreSessionUpdateConfig(this.handle, config);
    return nativeAi.coreSessionStartMicAsync(this.handle, 'managed');
  }

  pause(paused: boolean): Promise<boolean> {
    return nativeAi.coreSessionSetPausedAsync(this.handle, paused);
  }

  stop(): Promise<boolean> {
    return nativeAi.coreSessionStopAsync(this.handle);
  }

  close(): void {
    nativeAi.coreSessionRelease(this.handle);
    this.handle = 0;
  }
}
