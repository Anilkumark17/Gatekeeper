export default async function* reporter(events) {
  for await (const {type, data} of events) {
    if (type === 'test:pass' || type === 'test:fail' || type === 'test:summary') {
      yield JSON.stringify({
        type,
        entry: data.entryFile ?? data.file ?? null,
        file: data.file ?? null,
        name: data.name ?? null,
        skip: Boolean(data.skip || data.todo),
        counts: data.counts ?? null,
      }) + '\n';
    }
  }
}
