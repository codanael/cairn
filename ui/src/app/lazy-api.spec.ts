import { client } from './api/client.gen';
import { CatalogApi } from './catalog-api';
import { MetamodelApi } from './metamodel-api';

function reply(status: number, body: unknown): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

// CatalogApi and MetamodelApi, apart from ApiService: the same URLs, headers and errors.
describe('services of the pages loaded on first use', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  it('sends a write with its path, JSON body and change headers', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(reply(200, { code: 'a' }));
    await new CatalogApi().updateLookupValue('os family', 'a', { label: 'A' }, { actor: 'Łukasz', reason: 'tidy' });
    const request = fetch.mock.calls[0][0] as Request;
    expect(request.method).toBe('PATCH');
    expect(request.url).toBe('http://cairn.test/lookup-lists/os%20family/values/a');
    expect(request.headers.get('Content-Type')).toBe('application/json');
    expect(request.headers.get('X-Actor')).toBe('%C5%81ukasz');
    expect(request.headers.get('X-Cairn-Origin')).toBe('ui');
    expect(await request.json()).toEqual({ label: 'A' });
  });

  it('sends the query of a read and gives its answer', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(reply(200, { items: [], total: 0 }));
    expect(await new CatalogApi().endOfSupport(30, 50, 100)).toEqual({ items: [], total: 0 });
    const request = fetch.mock.calls[0][0] as Request;
    expect(request.method).toBe('GET');
    expect(request.url).toBe('http://cairn.test/reports/end-of-support?within_days=30&limit=50&offset=100');
  });

  it('accepts an empty answer to a delete, and throws the detail of a refusal', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(reply(204, null));
    await expect(new MetamodelApi().deleteClass('kiosk', { actor: 'ada' })).resolves.toBeUndefined();
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(reply(422, { detail: 'items use this product model' }));
    await expect(new CatalogApi().deleteProductModel('m-1', { actor: 'ada' })).rejects.toMatchObject({
      status: 422,
      message: 'items use this product model',
    });
  });
});
