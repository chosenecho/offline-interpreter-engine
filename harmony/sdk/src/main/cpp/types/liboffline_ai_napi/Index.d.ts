export interface NativeCoreModelConfig {
  vadOnnxPath: string; asrEncoderOnnxPath: string; asrEncoderOmcPath: string; asrEncoderCacheDir: string;
  asrLlmGgufPath: string; camppOmcPath: string; camppOnnxPath: string; camppCacheDir: string;
  translatorGgufPath: string; asrDecodeThreads: number; asrPrefillThreads: number;
  translatorDecodeThreads: number; translatorPrefillThreads: number; translatorCtxLen: number;
}
export interface NativeTtsModelConfig {
  kokoroOnnxPath: string; kokoroVoicesPath: string; kokoroTokensPath: string;
  kokoroLexiconZhPath: string; kokoroLexiconEnPath: string; kokoroThreads: number;
}
export interface NativeCoreEngineStatus {
  segmenterBackend: string; asrBackend: string; speakerBackend: string; translatorBackend: string; ttsBackend: string;
  vadReady: boolean; asrReady: boolean; translatorReady: boolean; speakerReady: boolean; ttsReady: boolean;
}
export interface NativeSessionConfig {
  targetLangCode: string; lockedSourceLang: string; hotwordsCsv: string; vadPresetId: string; sensitivityId: string;
  speechSpeedRate: number; ttsSpeakerKey: string; muted: boolean; voiceprintEnabled: boolean;
  multiSpeakerEnabled: boolean; thermalTier: string; uiPreviewSuppressed: boolean;
  allowReplayWhilePaused?: boolean;
}
export interface NativeAudioRouteInfo { builtInMicName: string; isBuiltInMicAvailable: boolean; isMicLocked: boolean; }
export interface NativeEnrollResult { ok: boolean; errorMessage: string; anchors: Float32Array[]; }
export interface NativeReplayRunResult {
  ok: boolean; errorMessage: string; metricsJson: string; turnCount: number; speakerCount: number;
  promptLeakCount: number; p50LatencyMs: number; p90LatencyMs: number; maxPartialGapMs: number;
  avgCachedTokens: number; procCpuMs: number; rssEndMb: number;
}
export interface NativeSentenceInput {
  idx: number; source: string; translation: string; state: string; speakerId: string;
  startSec: number; endSec: number; utteranceId: number;
}
export interface NativeSubtitleInput {
  id: number; role: string; detectedLang: string; originalText: string; translatedText: string | null;
  speakerId: string; timestampMs: number; sentences: NativeSentenceInput[];
}
export interface NativeSpeakerInput { id: string; defaultLabel: string; customName: string; colorIndex: number; sampleCount: number; }

export const coreSessionCreate: (onEvent: (eventType: string, payloadJson: string) => void) => number;
export const coreSessionInitCoreAsync: (handle: number, config: NativeCoreModelConfig) => Promise<NativeCoreEngineStatus>;
export const coreSessionInitTtsAsync: (handle: number, config: NativeTtsModelConfig) => Promise<NativeCoreEngineStatus>;
export const coreSessionUpdateConfig: (handle: number, config: NativeSessionConfig) => void;
export const coreSessionSetSelfVoiceprints: (handle: number, anchors: Float32Array[]) => void;
export const coreSessionSetUiPreviewSuppressed: (handle: number, suppressed: boolean) => void;
export const coreSessionSetThermalTier: (handle: number, tier: string) => void;
export const coreSessionHandleMemoryPressure: (handle: number, severe: boolean) => void;
export const coreSessionUnloadModelsAsync: (handle: number) => Promise<boolean>;
export const coreSessionQueryRouteInfo: (handle: number) => NativeAudioRouteInfo;
export const coreSessionStartMicAsync: (handle: number, sessionId: string) => Promise<boolean>;
export const coreSessionSetPausedAsync: (handle: number, paused: boolean) => Promise<boolean>;
export const coreSessionStopAsync: (handle: number) => Promise<boolean>;
export const coreSessionCancelPendingCapture: (handle: number) => void;
export const coreSessionWaitIdleAsync: (handle: number) => Promise<void>;
export type ManualPlaybackStatus = 'COMPLETED' | 'CANCELLED' | 'BLOCKED' | 'INVALID_REQUEST' |
  'MODEL_UNAVAILABLE' | 'SYNTHESIS_FAILED' | 'OUTPUT_UNAVAILABLE' | 'OUTPUT_INTERRUPTED' | 'INTERNAL_ERROR';
export type ManualPlaybackReason = 'drained' | 'replaced' | 'user_stop' | 'session_released' | 'paused' |
  'thermal_hot' | 'empty_text' | 'unsupported_language' | 'invalid_session' | 'not_ready' | 'load_failed' | 'engine_error' |
  'no_audio' | 'no_sink' | 'no_private_route' | 'renderer_start_failed' | 'route_changed' | 'interrupted' |
  'renderer_error' | 'scheduler_unavailable' | 'unexpected_error';
export interface NativeManualPlaybackResult {
  requestId: string;
  status: ManualPlaybackStatus;
  reason: ManualPlaybackReason;
}
export interface NativeManualPlaybackRequest {
  requestId: string;
  result: Promise<NativeManualPlaybackResult>;
}
export const coreSessionReplayTextWithResult: (handle: number, text: string, targetLang: string, recordId: number) => NativeManualPlaybackRequest;
export const coreSessionPreviewVoiceWithResult: (handle: number, speakerKey: string, sampleLang: string, sampleText: string) => NativeManualPlaybackRequest;
export const coreSessionReplayTextAsync: (handle: number, text: string, targetLang: string, recordId: number) => Promise<boolean>;
export const coreSessionPreviewVoiceAsync: (handle: number, speakerKey: string, sampleLang: string, sampleText: string) => Promise<boolean>;
export const coreSessionCancelPlayback: (handle: number) => void;
export const coreSessionEnrollPcmAsync: (handle: number, samples: Float32Array) => Promise<boolean>;
export const coreSessionEnrollVoiceprintAsync: (handle: number, durationMs: number, onProgress: (progress: number, rms: number) => void) => Promise<NativeEnrollResult>;
export const coreSessionRenameSpeaker: (handle: number, speakerId: string, newName: string) => boolean;
export const coreSessionMergeSpeakers: (handle: number, fromId: string, intoId: string) => boolean;
export const coreSessionLoadRecords: (handle: number, records: NativeSubtitleInput[], speakers: NativeSpeakerInput[]) => void;
export const coreSessionClearWithUndo: (handle: number) => boolean;
export const coreSessionUndoClear: (handle: number) => boolean;
export const coreSessionDiscardUndo: (handle: number) => void;
export const coreSessionRunReplayAsync: (handle: number, filePath: string, fileName: string, targetLangCode: string, realTimePacing: boolean, enableTts?: boolean) => Promise<NativeReplayRunResult>;
export const coreSessionRelease: (handle: number) => void;
export const pcmCreate: (event: (type: string, json: string) => void, audio: (id: number, hz: number, data: Int16Array) => void) => number;
export const pcmControl: (handle: number, op: string, text: string, flag: boolean) => Promise<boolean>;
export const pcmPush: (handle: number, samples: Float32Array, enroll: boolean) => boolean;
export const pcmRelease: (handle: number) => void;
