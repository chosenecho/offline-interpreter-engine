// Test sample entry only. Feed synthetic PCM and retain synthesized speech in the test sandbox.
import { common } from '@kit.AbilityKit';
import { fileIo } from '@kit.CoreFileKit';
import { PcmInterpreter } from 'offline-interpreter-engine';

@Entry
@Component
struct Index {
  @State status: string = 'Preparing';
  private root: string = '';

  private save(name: string, text: string): void {
    const file = fileIo.openSync(this.root + name, fileIo.OpenMode.CREATE | fileIo.OpenMode.WRITE_ONLY | fileIo.OpenMode.TRUNC);
    try { fileIo.writeSync(file.fd, text); } finally { fileIo.closeSync(file); }
  }

  aboutToAppear(): void {
    this.root = (getContext(this) as common.UIAbilityContext).filesDir + '/q4accept/';
    void this.run().catch((err: Error) => {
      this.status = 'Failed';
      this.save('failed.txt', String(err));
    });
  }

  private async run(): Promise<void> {
    for (const stem of ['01_single_speaker_talk', '02_two_speaker_dialog']) {
      this.status = stem;
      const path = this.root + stem + '.pcm';
      const input = fileIo.openSync(path, fileIo.OpenMode.READ_ONLY);
      const bytes = new ArrayBuffer(fileIo.statSync(path).size);
      try {
        if (fileIo.readSync(input.fd, bytes) !== bytes.byteLength) throw new Error('short input');
      } finally { fileIo.closeSync(input); }
      const pcm = new Int16Array(bytes);
      const chunks: Int16Array[] = [];
      const ids: number[] = [];
      let lost = false;
      const events: string[] = [];
      const sdk = new PcmInterpreter((type: string, data: string): void => {
        if (type === 'backpressure' && data === 'true') lost = true;
        if (type !== 'audioLevel') events.push(type);
        if (type === 'subtitles') this.save(stem + '.cards.json', data);
      }, (id: number, sr: number, audio: Int16Array): void => {
        if (sr !== 16000) lost = true;
        chunks.push(audio);
        ids.push(id);
      });
      try {
        if (!await sdk.load(this.root, true) || !await sdk.start('zh', false)) throw new Error('init');
        const start = Date.now();
        for (let i = 0; i < pcm.length; i += 640) {
          const block = new Float32Array(Math.min(640, pcm.length - i));
          for (let j = 0; j < block.length; j++) block[j] = pcm[i + j] / 32768;
          if (!sdk.push(block)) throw new Error('push');
          const delay = start + (i + block.length) / 16 - Date.now();
          if (delay > 0) await new Promise<void>((resolve) => { setTimeout(resolve, delay); });
        }
        if (!await sdk.finish()) throw new Error('finish');
        await new Promise<void>((resolve) => { setTimeout(resolve, 400); });
        this.save(stem + '.events.json', JSON.stringify(events));
        if (lost || !chunks.length) throw new Error('missing PCM ' + chunks.length + ' lost=' + lost);
        const out = fileIo.openSync(this.root + stem + '.speech.pcm',
          fileIo.OpenMode.CREATE | fileIo.OpenMode.WRITE_ONLY | fileIo.OpenMode.TRUNC);
        try {
          for (const chunk of chunks) {
            if (fileIo.writeSync(out.fd, chunk.buffer) !== chunk.byteLength) throw new Error('short output');
          }
        } finally { fileIo.closeSync(out); }
        this.save(stem + '.ids.json', JSON.stringify(ids));
      } finally { sdk.close(); }
    }
    this.status = 'Done';
    this.save('done.txt', 'ok');
  }
  build() { Column() { Text(this.status) } }
}
