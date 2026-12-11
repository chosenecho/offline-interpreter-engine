import { UIAbility } from '@kit.AbilityKit';
import { window } from '@kit.ArkUI';

export default class EntryAbility extends UIAbility {
  onWindowStageCreate(stage: window.WindowStage): void {
    try {
      stage.loadContent('pages/Index').catch(() => {
        console.error('Cannot load the interpreter sample page');
      });
    } catch (_) {
      console.error('Cannot open the interpreter sample window');
    }
  }
}
