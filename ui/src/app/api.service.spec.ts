import { client } from './api/client.gen';
import { ApiService } from './api.service';

function reply(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const report = { applied: false, total: 1, created: 0, updated: 0, unchanged: 0, errors: 1, rows: [] };

describe('ApiService', () => {
  // Requests need an absolute URL outside a browser.
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  it('sends the CSV text as is, with percent-encoded change details', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(reply(200, { ...report, errors: 0 }));
    await new ApiService().importCsv('cis', 'class,name\nserver,a\n', true, { actor: 'Łukasz', reason: '50% done' });
    const request = fetch.mock.calls[0][0] as Request;
    expect(request.url).toContain('/imports/cis?apply=true');
    expect(request.headers.get('Content-Type')).toBe('text/csv');
    expect(request.headers.get('X-Actor')).toBe('%C5%81ukasz');
    expect(request.headers.get('X-Change-Reason')).toBe('50%25%20done');
    expect(await request.text()).toBe('class,name\nserver,a\n');
  });

  it('gives the row report of a refused import instead of throwing', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(reply(422, report));
    const result = await new ApiService().importCsv('relationships', 'x', true, { actor: '' });
    expect(result.errors).toBe(1);
  });

  it('throws when the file cannot be read at all', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(reply(422, { detail: 'the file is empty' }));
    await expect(new ApiService().importCsv('cis', '', false, { actor: '' })).rejects.toMatchObject({
      status: 422,
      message: 'the file is empty',
    });
  });
});
