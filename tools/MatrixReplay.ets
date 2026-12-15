// Staged in the SDK sample by the benchmark runner. No microphone. Speech output requires an explicit test marker.
import { common } from '@kit.AbilityKit';
import { fileIo } from '@kit.CoreFileKit';
import { util } from '@kit.ArkTS';
import engine, { NativeCoreModelConfig, NativeTtsModelConfig, NativeSessionConfig } from 'offline-interpreter-engine';

@Entry
@Component
struct Index {
  @State status: string = 'Preparing';
  private root: string = '';

  private save(name: string, text: string): void {
    const file = fileIo.openSync(this.root + '/' + name, fileIo.OpenMode.CREATE | fileIo.OpenMode.WRITE_ONLY | fileIo.OpenMode.TRUNC);
    try { fileIo.writeSync(file.fd, text); }
    finally { fileIo.closeSync(file); }
  }

  aboutToAppear(): void {
    this.root = (getContext(this) as common.UIAbilityContext).filesDir + '/q4accept';
    void this.run().catch((err: Error) => {
      this.status = 'Failed';
      this.save('failed.txt', String(err));
    });
  }

  private async run(): Promise<void> {
    const root = this.root + '/';
    for (const marker of ['done.txt', 'failed.txt']) {
      if (fileIo.accessSync(root + marker)) fileIo.unlinkSync(root + marker);
    }
    const runId = util.generateRandomUUID();
    const manual = fileIo.accessSync(root + 'manual.flag');
    const speech = manual || fileIo.accessSync(root + 'speech.flag');
    const variants: string[] = fileIo.accessSync(root + 'q4only.flag') ? ['q4_k_m'] : ['q4_k_m', 'q8_0'];
    const threads = fileIo.accessSync(root + 'six.flag') ? 6 : 4;
    const inputs: string[] = ['01_single_speaker_talk', '02_two_speaker_dialog'];
    for (const variant of variants) {
      const handle = engine.coreSessionCreate((type: string, json: string): void => {});
      try {
        const config: NativeCoreModelConfig = {
          vadOnnxPath: root + 'silero-vad-v5/silero_vad.onnx',
          asrEncoderOnnxPath: root + 'qwen3-asr-0.6b/qwen3_asr_encoder.int8.onnx',
          asrLlmGgufPath: root + 'qwen3-asr-0.6b/qwen3-asr-0.6b-' + variant + '.gguf',
          camppOnnxPath: root + 'campp/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx',
          translatorGgufPath: root + 'hy-mt3-1.8b/Hy-MT3-1.8B-Q4_K_M.gguf',
          asrEncoderOmcPath: '', asrEncoderCacheDir: '', camppOmcPath: '', camppCacheDir: '',
          asrDecodeThreads: 2, asrPrefillThreads: threads, translatorDecodeThreads: 2, translatorPrefillThreads: threads, translatorCtxLen: 512
        };
        const state = await engine.coreSessionInitCoreAsync(handle, config);
        const status = JSON.parse(JSON.stringify(state)) as Record<string, Object>;
        status['runId'] = runId;
        this.save(variant + '.status.json', JSON.stringify(status));
        if (!state.asrReady || !state.translatorReady || !state.speakerReady || !state.vadReady) throw new Error('init');
        if (speech) {
          const path = root + 'matcha-zh-en/';
          const voice: NativeTtsModelConfig = {
            kokoroOnnxPath: path + 'model-steps-3.onnx', kokoroVoicesPath: path + 'vocos-16khz-univ.onnx',
            kokoroTokensPath: path + 'tokens.txt', kokoroLexiconZhPath: path + 'lexicon.txt',
            kokoroLexiconEnPath: path + 'lexicon-us-en.txt', kokoroThreads: 4
          };
          if (!(await engine.coreSessionInitTtsAsync(handle, voice)).ttsReady) throw new Error('TTS init');
          const settings: NativeSessionConfig = {
            targetLangCode: 'zh', lockedSourceLang: '', hotwordsCsv: '', vadPresetId: 'BALANCED',
            sensitivityId: 'STANDARD', speechSpeedRate: 1.4, ttsSpeakerKey: '', muted: false,
            voiceprintEnabled: false, multiSpeakerEnabled: true, thermalTier: 'NORMAL', uiPreviewSuppressed: false
          };
          engine.coreSessionUpdateConfig(handle, settings);
          if (manual) {
            const phrases = ['是。', '不。', '好好检查，不要重复。', '生产力下降了百分之三点五。',
              '是的，切换到纯直接提示词消除了所有泄露的头部信息，并提升了缓存命中率。',
              '检查最终报告。', '那真是好消息。', '那真是好消息。'];
            const outcomes: string[] = [];
            for (const speed of [1.0, 1.4]) {
              settings.speechSpeedRate = speed;
              engine.coreSessionUpdateConfig(handle, settings);
              for (let index = 0; index < phrases.length; ++index) {
                this.status = `${speed}× ${phrases[index]}`;
                const start = Date.now();
                const request = engine.coreSessionReplayTextWithResult(handle, phrases[index], 'zh', index + 1);
                const result = await request.result;
                outcomes.push(`${speed} ${index} ${result.status} ${result.reason} ${Date.now() - start}`);
                this.save(variant + '.playback.json', JSON.stringify(outcomes));
                if (result.status !== 'COMPLETED' || result.reason !== 'drained') throw new Error(result.reason);
              }
            }
            continue;
          }
        }
        for (const stem of inputs) {
          this.status = variant + ' ' + stem;
          const name = stem + '.pcm';
          const result = await engine.coreSessionRunReplayAsync(handle, root + name, name, 'zh', true, speech);
          if (!result.ok || !result.turnCount) throw new Error(result.errorMessage);
          const metrics = JSON.parse(result.metricsJson) as Record<string, Object>;
          metrics['runId'] = runId;
          metrics['speechRequired'] = speech;
          this.save(variant + '-' + stem + '.metrics.json', JSON.stringify(metrics));
        }
      } finally { engine.coreSessionRelease(handle); }
    }
    const completion: Record<string, Object> = {
      'runId': runId, 'manual': manual, 'speech': speech, 'variants': variants
    };
    this.save('done.txt', JSON.stringify(completion));
    this.status = 'Done';
  }
  build() { Column() { Text(this.status) } }
}
