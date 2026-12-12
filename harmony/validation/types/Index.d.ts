declare const tests: {
  run(index: number, privateDir: string, runId?: string): Promise<number>;
  cancel(): void;
};
export default tests;
