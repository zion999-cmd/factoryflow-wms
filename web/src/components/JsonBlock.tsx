/** Raw facts (approval subject, command result) rendered read-only and searchable. */
export function JsonBlock({ value }: { value: unknown }) {
  return (
    <pre
      style={{
        background: '#fafafa',
        border: '1px solid #eee',
        borderRadius: 6,
        padding: 12,
        fontSize: 12,
        maxHeight: 320,
        overflow: 'auto',
        margin: 0,
      }}
    >
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}
