import { client } from './api/client.gen';
import { ApiService } from './api.service';

describe('ApiService origin', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  it('marks the changes of the web UI with X-Cairn-Origin: ui', async () => {
    const body = { id: 'a', class: 'server', name: 'web01', lifecycle: 'active', attrs: {}, row_version: 1 };
    const fetch = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response(JSON.stringify(body), { status: 201, headers: { 'Content-Type': 'application/json' } }));
    await new ApiService().createCi({ class: 'server', name: 'web01' }, { actor: 'ana' });
    const request = fetch.mock.calls[0][0] as Request;
    expect(request.headers.get('X-Cairn-Origin')).toBe('ui');
    expect(request.headers.get('X-Actor')).toBe('ana');
  });
});
