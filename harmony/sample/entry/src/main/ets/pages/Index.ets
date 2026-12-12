import { abilityAccessCtrl, common } from '@kit.AbilityKit';
import { fileIo } from '@kit.CoreFileKit';
import { Microphone, PcmInterpreter } from 'offline-interpreter-engine';

interface Card {
  speakerId: string | null;
  originalText: string;
  translatedText: string | null;
}
interface Update { card: Card; }

@Entry
@Component
struct Index {
  @State message: string = '请准备 files/models 和 files/input.pcm';
  @State busy: boolean = false;
  @State outputNotice: string = '';
  @State target: string = 'zh';
  @State filterSelf: boolean = false;
  @State listening: boolean = false;
  @State paused: boolean = false;
  private generation: number = 0;
  private microphone?: Microphone;
  private starting?: Microphone;

  private onEvent(type: string, json: string, token: number): void {
    if (this.generation !== token) return;
    if (type === 'outputMuted') {
      this.outputNotice = '播报中断，请检查耳机和媒体输出';
    } else if (type === 'subtitleUpsert') {
      const update = JSON.parse(json) as Update;
      const speaker = update.card.speakerId;
      this.message = (speaker ? '说话人 ' + speaker + '\n' : '') +
        update.card.originalText + '\n' + (update.card.translatedText ?? '');
    }
  }

  private enrollment(root: string): Float32Array {
    try {
      const path = root + '/self.pcm';
      const size = fileIo.statSync(path).size;
      if (size < 32000 || size > 960000 || size % 2 !== 0) {
        throw new Error('self.pcm 需要 1 至 30 秒的单声道 16 kHz PCM16');
      }
      const file = fileIo.openSync(path, fileIo.OpenMode.READ_ONLY);
      try {
        const bytes = new ArrayBuffer(size);
        if (fileIo.readSync(file.fd, bytes) !== size) throw new Error('self.pcm 读取不完整');
        const samples = new Int16Array(bytes);
        const result = new Float32Array(samples.length);
        for (let i = 0; i < samples.length; ++i) result[i] = samples[i] / 32768;
        return result;
      } finally {
        fileIo.closeSync(file);
      }
    } catch (err) {
      throw new Error('无法读取 files/self.pcm，请检查文件和格式。' + String(err));
    }
  }

  private async replay(root: string, token: number): Promise<void> {
    let received = 0;
    const sdk = new PcmInterpreter((type: string, data: string) => this.onEvent(type, data, token),
      (_id: number, _hz: number, pcm: Int16Array) => { received += pcm.length; });
    try {
      if (!await sdk.load(root + '/models')) throw new Error('模型加载失败，请检查 files/models');
      if (token !== this.generation) return;
      if (this.filterSelf && !sdk.enroll(this.enrollment(root))) {
        throw new Error('声纹注册失败，请检查 self.pcm');
      }
      if (!await sdk.start(this.target, this.filterSelf)) throw new Error('启动失败');
      if (token !== this.generation) return;
      const file = fileIo.openSync(root + '/input.pcm', fileIo.OpenMode.READ_ONLY);
      try {
        const chunk = new ArrayBuffer(1280);
        while (token === this.generation) {
          const n = fileIo.readSync(file.fd, chunk);
          if (n === 0) break;
          if (n % 2 !== 0) throw new Error('请输入 16 kHz 单声道 PCM16 文件');
          const raw = new Int16Array(chunk, 0, n / 2);
          const frame = new Float32Array(raw.length);
          for (let i = 0; i < raw.length; i++) frame[i] = raw[i] / 32768;
          if (!sdk.push(frame)) throw new Error('输入失败');
          await new Promise<void>((resolve: () => void) => { setTimeout(resolve, 40); });
        }
      } catch (err) {
        throw new Error('PCM 回放失败 ' + String(err));
      } finally {
        fileIo.closeSync(file);
      }
      if (token === this.generation) {
        if (!await sdk.finish()) throw new Error('音频收尾失败');
        if (token === this.generation) this.message = '收到合成音频 ' + received + ' 个采样点';
      } else {
        await sdk.stop();
      }
    } catch (err) {
      if (token === this.generation) this.message = String(err);
    } finally {
      sdk.close();
    }
  }

  private async run(external: boolean, speak: boolean): Promise<void> {
    if (this.busy || this.microphone) return;
    const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
    const token = ++this.generation;
    this.outputNotice = '';
    this.busy = true;
    this.message = '加载模型中';
    try {
      if (external) {
        await this.replay(context.filesDir, token);
        return;
      }
      const result = await abilityAccessCtrl.createAtManager().requestPermissionsFromUser(context,
        ['ohos.permission.MICROPHONE']);
      if (result.authResults[0] !== 0) throw new Error('需要麦克风权限');
      if (token !== this.generation) return;
      const mic = new Microphone((type: string, json: string) => this.onEvent(type, json, token));
      let started = false;
      try {
        if (!await mic.load(context.filesDir + '/models', speak)) throw new Error('模型加载失败');
        if (token !== this.generation) return;
        if (this.filterSelf) {
          if (!await mic.enrollPcm(this.enrollment(context.filesDir))) throw new Error('声纹注册失败，请检查 self.pcm');
          if (token !== this.generation) return;
        }
        this.starting = mic;
        if (!await mic.start(this.target, this.filterSelf)) throw new Error('启动失败');
        if (token !== this.generation) return;
        this.microphone = mic;
        this.listening = true;
        started = true;
        this.message = '正在听译';
      } finally {
        this.starting = undefined;
        if (!started) mic.close();
      }
    } catch (err) {
      if (token === this.generation) this.message = String(err);
    } finally {
      this.busy = false;
    }
  }

  private async togglePause(): Promise<void> {
    const mic = this.microphone;
    if (!mic || this.busy) return;
    const token = this.generation;
    const next = !this.paused;
    this.busy = true;
    try {
      if (!await mic.pause(next)) throw new Error('切换暂停状态失败');
      if (token === this.generation) this.paused = next;
    } catch (err) {
      if (token === this.generation) this.message = String(err);
    } finally {
      if (token === this.generation) this.busy = false;
    }
  }

  private async stop(): Promise<void> {
    this.generation++;
    this.starting?.cancelPendingCapture();
    this.listening = false;
    this.paused = false;
    this.outputNotice = '';
    this.message = '已停止';
    const mic = this.microphone;
    if (mic) {
      this.microphone = undefined;
      this.busy = true;
      try { await mic.stop(); } catch (err) {
        this.message = String(err);
      } finally { mic.close(); this.busy = false; }
    }
  }

  onPageHide(): void { this.stop(); }

  build() {
    Scroll() {
      Column({ space: 12 }) {
        Button(this.target === 'zh' ? '译成中文' : '译成英语')
          .enabled(!this.busy && !this.listening)
          .onClick(() => { this.target = this.target === 'zh' ? 'en' : 'zh'; })
        Button(this.filterSelf ? '本人过滤已开启' : '本人过滤已关闭')
          .enabled(!this.busy && !this.listening)
          .onClick(() => { this.filterSelf = !this.filterSelf; })
        if (this.filterSelf) {
          Text('使用 files/self.pcm 注册本人声纹，仅在当前会话内生效。')
        }
        Button('麦克风听译').enabled(!this.busy && !this.listening).onClick(() => { this.run(false, true); })
        Button('仅字幕').enabled(!this.busy && !this.listening).onClick(() => { this.run(false, false); })
        Button('外部 PCM 回放').enabled(!this.busy && !this.listening).onClick(() => { this.run(true, true); })
        Button(this.paused ? '恢复听译' : '暂停听译').enabled(this.listening && !this.busy)
          .onClick(() => { this.togglePause(); })
        Button('停止').onClick(() => { this.stop(); })
        if (this.outputNotice.length > 0) {
          Text(this.outputNotice)
        }
        Text(this.message)
      }.padding(24).width('100%')
    }
  }
}
