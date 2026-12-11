import { abilityAccessCtrl, common } from '@kit.AbilityKit';
import { fileIo } from '@kit.CoreFileKit';
import { Microphone, PcmInterpreter } from 'offline-interpreter-engine';

interface Card {
  originalText: string;
  translatedText: string | null;
}
interface Update { card: Card; }

@Entry
@Component
struct Index {
  @State message: string = '请准备 files/models 和 files/input.pcm';
  @State busy: boolean = false;
  private generation: number = 0;
  private microphone?: Microphone;

  private onEvent(type: string, json: string, token: number): void {
    if (this.generation === token && type === 'subtitleUpsert') {
      const update = JSON.parse(json) as Update;
      this.message = update.card.originalText + '\n' + (update.card.translatedText ?? '');
    }
  }

  private async replay(root: string, token: number): Promise<void> {
    let received = 0;
    const sdk = new PcmInterpreter((type: string, data: string) => this.onEvent(type, data, token),
      (_id: number, _hz: number, pcm: Int16Array) => { received += pcm.length; });
    try {
      if (!await sdk.load(root + '/models') || !await sdk.start()) {
        throw new Error('模型或会话初始化失败');
      }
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
        if (!await mic.start()) throw new Error('启动失败');
        if (token !== this.generation) return;
        this.microphone = mic;
        started = true;
        this.message = '正在听译';
      } finally {
        if (!started) mic.close();
      }
    } catch (err) {
      if (token === this.generation) this.message = String(err);
    } finally {
      this.busy = false;
    }
  }

  private async stop(): Promise<void> {
    this.generation++;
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
    Column({ space: 16 }) {
      Button('麦克风听译').onClick(() => { this.run(false, true); })
      Button('仅字幕').onClick(() => { this.run(false, false); })
      Button('外部 PCM 回放').onClick(() => { this.run(true, true); })
      Button('停止').onClick(() => { this.stop(); })
      Text(this.message)
    }.padding(24).width('100%')
  }
}
