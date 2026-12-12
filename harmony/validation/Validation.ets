import { hilog } from '@kit.PerformanceAnalysisKit';
import tests from 'liboi_tests.so';

const SUITES: string[] = ['test_native_core', 'test_core_logic', 'test_property_suite', 'test_sdk'];

@Entry
@Component
struct Validation {
  @State private report: string = '';
  @State private status: string = '准备测试';
  private started: boolean = false;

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
    hilog.info(0x3201, 'OiValidation', '%{public}s DONE %{public}d/%{public}d', runId, passed, SUITES.length);
  }

  build() {
    Column({ space: 16 }) {
      Text('离线同传引擎 · 原生测试').fontSize(22).fontWeight(FontWeight.Bold)
      Text(this.status).fontSize(18)
      Text(this.report).fontSize(16).lineHeight(28)
    }.padding(24).width('100%').height('100%').justifyContent(FlexAlign.Center)
  }
}
