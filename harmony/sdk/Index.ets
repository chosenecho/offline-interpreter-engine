import nativeAi from 'liboffline_ai_napi.so';

export { NativeManualPlaybackRequest, NativeManualPlaybackResult, ManualPlaybackStatus, ManualPlaybackReason,
  NativeAudioRouteInfo, NativeCoreEngineStatus, NativeCoreModelConfig, NativeEnrollResult,
  NativeReplayRunResult, NativeSentenceInput, NativeSessionConfig, NativeSpeakerInput,
  NativeSubtitleInput, NativeTtsModelConfig } from 'liboffline_ai_napi.so';
export default nativeAi;

export class PcmInterpreter {
  private handle: number;

  constructor(event: (type: string, data: string) => void,
    audio: (subtitleId: number, rate: number, samples: Int16Array) => void) {
    this.handle = nativeAi.pcmCreate(event, audio);
    if (this.handle === 0) {
      throw new Error('Cannot create interpreter');
    }
  }

  load(directory: string, tts: boolean = true): Promise<boolean> {
    return nativeAi.pcmControl(this.handle, 'load', directory, tts);
  }

  enroll(samples: Float32Array): boolean {
    return nativeAi.pcmPush(this.handle, samples, true);
  }

  start(target: string = 'zh', filterSelf: boolean = true): Promise<boolean> {
    return nativeAi.pcmControl(this.handle, 'start', target, filterSelf);
  }

  push(samples: Float32Array): boolean {
    return nativeAi.pcmPush(this.handle, samples, false);
  }

  pause(paused: boolean): Promise<boolean> {
    return nativeAi.pcmControl(this.handle, 'pause', '', paused);
  }

  finish(): Promise<boolean> {
    return nativeAi.pcmControl(this.handle, 'finish', '', false);
  }

  stop(): Promise<boolean> {
    return nativeAi.pcmControl(this.handle, 'stop', '', false);
  }

  close(): void {
    nativeAi.pcmRelease(this.handle);
    this.handle = 0;
  }
}
export { Microphone } from './src/main/ets/Microphone';
