import { hilog } from '@kit.PerformanceAnalysisKit';
import tests from 'liboi_tests.so';
import { REPLAY_ENABLED } from '../ValidationConfig';

const SUITES: string[] = ['test_native_core', 'test_core_logic', 'test_property_suite', 'test_sdk'];

@Entry
@Component
struct Validation {
  @State private report: string = '';
  @State private status: string = '准备测试';
  private started: boolean = false;
  @State private ready: boolean = false;
  @State private running: boolean = false;
  @State private stopping: boolean = false;
  @State private replayStatus: string = '请先在应用私有目录 oi-validation 中准备模型和合成样本';

  aboutToAppear(): void {
    if (this.started) return;
    this.started = true;
    this.execute().catch(() => {
      this.status = '测试中断';
      hilog.error(0x3201, 'OiValidation', 'Execution interrupted');
    });
  }

  private async execute(): Promise<void> {
    const context = this.getUIContext().getHostContext();
    if (!context) throw new Error('No application context');
    const runId = Date.now().toString();
    let passed = 0;
    for (let i = 0; i < SUITES.length; i++) {
      const name = SUITES[i];
      this.status = '正在运行 ' + name;
      hilog.info(0x3201, 'OiValidation', '%{public}s BEGIN %{public}s', runId, name);
      const result = await tests.run(i, context.cacheDir);
      hilog.info(0x3201, 'OiValidation', '%{public}s END %{public}s code=%{public}d', runId, name, result);
      if (result === 0) passed++;
      this.report += name + '   ' + (result === 0 ? '通过' : '失败 ' + result.toString()) + '\n';
    }
    this.status = passed.toString() + ' / ' + SUITES.length.toString() + ' 通过';
    this.ready = passed === SUITES.length;
    hilog.info(0x3201, 'OiValidation', '%{public}s DONE %{public}d/%{public}d', runId, passed, SUITES.length);
  }

  private async replay(index: number): Promise<void> {
    const context = this.getUIContext().getHostContext();
    if (!context || this.running || !this.ready || !REPLAY_ENABLED) return;
    this.running = true;
    this.stopping = false;
    const runId = Date.now().toString();
    this.replayStatus = '正在静音回放，请保持前台。报告编号 ' + runId;
    try {
      const code = await tests.run(index, context.filesDir, runId);
      if (code === 0) {
        this.replayStatus = '回放完成，请导出报告评分。编号 ' + runId;
      } else if (code === 12) {
        this.replayStatus = '已停止。未完成的报告不计入验收';
      } else if (code === 3 || code === 4) {
        this.replayStatus = code === 3 ? '请检查合成样本文件' : '请检查模型目录和运行库';
      } else {
        this.replayStatus = '回放失败，错误码 ' + code.toString() + '。编号 ' + runId;
      }
      hilog.info(0x3201, 'OiValidation', '%{public}s PCM mode=%{public}d code=%{public}d', runId, index, code);
    } catch (_) {
      this.replayStatus = '无法启动回放，请核对测试库版本';
    } finally {
      this.running = false;
      this.stopping = false;
    }
  }

  private stopReplay(): void {
    if (!this.running || this.stopping) return;
    this.stopping = true;
    this.replayStatus = '正在释放模型，请稍候';
    tests.cancel();
  }

  aboutToDisappear(): void {
    this.stopReplay();
  }

  build() {
    Scroll() {
      Column({ space: 14 }) {
        Text('离线同传引擎 · 原生测试').fontSize(22).fontWeight(FontWeight.Bold)
        Text(this.status).fontSize(18)
        Text(this.report).fontSize(16).lineHeight(28)
        if (REPLAY_ENABLED && this.ready) {
          Text('合成样本回放').fontSize(18).fontWeight(FontWeight.Medium)
          Text('仅处理文件，不录音、不播放声音').fontSize(14)
          Text(this.replayStatus).fontSize(16)
          if (this.running) {
            Button('停止回放').enabled(!this.stopping).onClick(() => { this.stopReplay(); })
          } else {
            Button('对比声纹过滤开关').onClick(() => { this.replay(4); })
            Button('连续回放 1 分钟').onClick(() => { this.replay(5); })
            Button('连续回放 30 分钟').onClick(() => { this.replay(6); })
          }
        }
      }.padding(24).width('100%')
    }.width('100%').height('100%')
  }
}
