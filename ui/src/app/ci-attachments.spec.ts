import { TestBed } from '@angular/core/testing';
import { Attachment, AttachmentList } from './api';
import { ApiError } from './api.service';
import { CiAttachments, fileProblem, fileSize, uploadError } from './ci-attachments';
import { CiFiles } from './ci-files';
import { CollabApi } from './collab-api';
import { FakeApi, openForms, providers, settled } from './testing';

// The files of an item in "Files and links" (phase 7 step 2, ADR 0068).

const MIB = 1024 * 1024;

function file(id: string, extra: Partial<Attachment> = {}): Attachment {
  return {
    id,
    ci_id: '1',
    file_name: `file-${id}.pdf`,
    size_bytes: 2048,
    sha256: 'a'.repeat(64),
    media_type: 'application/pdf',
    scan_state: 'clean',
    created_by: 'ana',
    created_at: '2026-12-01T10:00:00Z',
    ...extra,
  };
}

class FakeFiles {
  list: AttachmentList = { ci_id: '1', max_files: 50, max_bytes: 10 * MIB, items: [] };
  added: { name: string; size: number; reason: string }[] = [];
  removed: string[] = [];
  downloaded: string[] = [];
  addFails: ApiError | null = null;

  files(): Promise<AttachmentList> {
    return Promise.resolve(this.list);
  }
  addFile(_ci: string, blob: Blob, name: string, change: { reason: string }): Promise<Attachment> {
    if (this.addFails) {
      return Promise.reject(this.addFails);
    }
    this.added.push({ name, size: blob.size, reason: change.reason });
    const made = file(`n${this.added.length}`, { file_name: name, size_bytes: blob.size });
    this.list = { ...this.list, items: [made, ...this.list.items] };
    return Promise.resolve(made);
  }
  fileContent(id: string): Promise<Blob> {
    this.downloaded.push(id);
    return Promise.resolve(new Blob(['content of ' + id]));
  }
  removeFile(id: string): Promise<void> {
    this.removed.push(id);
    this.list = { ...this.list, items: this.list.items.filter((f) => f.id !== id) };
    return Promise.resolve();
  }
  links() {
    return Promise.resolve({ ci_id: '1', items: [] });
  }
}

async function render(fake: FakeFiles, canWrite: boolean) {
  TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: CollabApi, useValue: fake }] });
  const fixture = TestBed.createComponent(CiAttachments);
  fixture.componentRef.setInput('ciId', '1');
  fixture.componentRef.setInput('canWrite', canWrite);
  await settled(fixture);
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

function choose(el: HTMLElement, files: File[]): void {
  const input = el.querySelector<HTMLInputElement>('#file-input')!;
  Object.defineProperty(input, 'files', { value: files, configurable: true });
  input.dispatchEvent(new Event('change'));
}

describe('Files of an item', () => {
  it('lists name, size, who, when and "Not scanned", and a reader may only download', async () => {
    const fake = new FakeFiles();
    fake.list.items = [file('1', { scan_state: 'not_scanned', size_bytes: 3 * MIB / 2 }), file('2')];
    const { el } = await render(fake, false);
    const rows = Array.from(el.querySelectorAll('#files-table tbody tr'));
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain('file-1.pdf');
    expect(rows[0].textContent).toContain('Not scanned');
    expect(rows[0].textContent).toContain('1.5 MB');
    expect(rows[0].textContent).toContain('ana');
    expect(rows[0].textContent).toContain('2026-12-01');
    expect(rows[1].textContent).not.toContain('Not scanned');
    expect(el.querySelector('#download-file-1')?.getAttribute('aria-label')).toBe('Download file-1.pdf');
    expect(el.querySelector('#remove-file-1')).toBeNull();
    expect(el.querySelector('#file-add-open')).toBeNull();
  });

  it('downloads through the API and saves the file under its name', async () => {
    const fake = new FakeFiles();
    fake.list.items = [file('1', { file_name: 'runbook.pdf' })];
    const { el, fixture } = await render(fake, false);
    const url = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
    const names: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      names.push(this.download);
    });
    el.querySelector<HTMLButtonElement>('#download-file-1')!.click();
    await settled(fixture);
    expect(fake.downloaded).toEqual(['1']);
    expect(names).toEqual(['runbook.pdf']);
    expect(await (url.mock.calls[0][0] as Blob).text()).toBe('content of 1');
    click.mockRestore();
    url.mockRestore();
  });

  it('adds a chosen file with the reason, and refuses a file too large before it asks the server', async () => {
    const fake = new FakeFiles();
    fake.list.max_bytes = 1000;
    const { el, fixture } = await render(fake, true);
    expect(el.querySelector('#files-none')?.textContent).toContain('No files are attached.');
    await openForms(el, fixture);
    expect(el.querySelector('#file-hint')?.textContent).toContain('Up to 1000 bytes.');
    choose(el, [new File([new Uint8Array(1001)], 'big.bin')]);
    await settled(fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('big.bin is larger than 1000 bytes.');
    expect(el.querySelector('.c-dropzone')?.getAttribute('aria-invalid')).toBe('true');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.added).toEqual([]);

    choose(el, [new File(['hello'], 'notes.txt')]);
    await settled(fixture);
    expect(el.querySelector('#file-chosen')?.textContent).toBe('notes.txt');
    const reason = el.querySelector<HTMLInputElement>('#fa-reason')!;
    reason.value = 'disk report';
    reason.dispatchEvent(new Event('input'));
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.added).toEqual([{ name: 'notes.txt', size: 5, reason: 'disk report' }]);
    expect(el.querySelector('#files-table')?.textContent).toContain('notes.txt');
    expect(el.querySelector('#file-input')).toBeNull(); // the form is closed again
  });

  it('takes a dropped file', async () => {
    const fake = new FakeFiles();
    const { el, fixture } = await render(fake, true);
    await openForms(el, fixture);
    const zone = el.querySelector<HTMLElement>('.c-dropzone')!;
    const over = new Event('dragover', { cancelable: true });
    zone.dispatchEvent(over);
    await settled(fixture);
    expect(over.defaultPrevented).toBe(true);
    expect(zone.classList).toContain('is-dragover');
    const drop = Object.assign(new Event('drop', { cancelable: true }), { dataTransfer: { files: [new File(['x'], 'dropped.png')] } });
    zone.dispatchEvent(drop);
    await settled(fixture);
    expect(zone.classList).not.toContain('is-dragover');
    expect(el.querySelector('#file-chosen')?.textContent).toBe('dropped.png');
  });

  it('keeps the drop zone lit while the file moves over its children', async () => {
    const fake = new FakeFiles();
    const { el, fixture } = await render(fake, true);
    await openForms(el, fixture);
    const zone = el.querySelector<HTMLElement>('.c-dropzone')!;
    const child = zone.querySelector<HTMLElement>('.c-dropzone__title')!;
    zone.dispatchEvent(new Event('dragenter', { cancelable: true }));
    await settled(fixture);
    expect(zone.classList).toContain('is-dragover');
    zone.dispatchEvent(new MouseEvent('dragleave', { relatedTarget: child })); // into a child: still over the zone
    await settled(fixture);
    expect(zone.classList).toContain('is-dragover');
    zone.dispatchEvent(new MouseEvent('dragleave', { relatedTarget: el })); // out of the zone
    await settled(fixture);
    expect(zone.classList).not.toContain('is-dragover');
    zone.dispatchEvent(new Event('dragenter', { cancelable: true }));
    zone.dispatchEvent(new MouseEvent('dragleave', { relatedTarget: null })); // out of the window
    await settled(fixture);
    expect(zone.classList).not.toContain('is-dragover');
  });

  it('says why the server refused a file', async () => {
    expect(uploadError(new ApiError(422, 'programs and scripts are refused'), 'tool.sh', 10 * MIB)).toBe('tool.sh could not be saved: programs and scripts are refused.');
    expect(uploadError(new ApiError(422, 'the file was refused by the virus scan'), 'a.doc', 10 * MIB)).toContain('refused by the virus scan');
    expect(uploadError(new ApiError(413, ''), 'a.iso', 10 * MIB)).toBe('a.iso is larger than 10 MB. Choose a smaller file.');
    expect(uploadError(new ApiError(503, 'x'), 'a.doc', 10 * MIB)).toContain('could not be checked for viruses');

    const fake = new FakeFiles();
    fake.addFails = new ApiError(422, 'an item holds at most 50 files: remove one first');
    const { el, fixture } = await render(fake, true);
    await openForms(el, fixture);
    choose(el, [new File(['hello'], 'a.txt')]);
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('at most 50 files');
  });

  it('removes a file after a question, and says when the item is full', async () => {
    const fake = new FakeFiles();
    fake.list.items = [file('1')];
    const { el, fixture } = await render(fake, true);
    el.querySelector<HTMLButtonElement>('#remove-file-1')!.click();
    await settled(fixture);
    expect(el.querySelector('dialog h3')?.textContent).toContain('Remove the file file-1.pdf?');
    el.querySelector<HTMLFormElement>('dialog form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.removed).toEqual(['1']);
    expect(el.querySelector('#files-none')).not.toBeNull();

    const full = new FakeFiles();
    full.list = { ...full.list, max_files: 2, items: [file('1'), file('2')] };
    TestBed.resetTestingModule();
    const again = await render(full, true);
    expect(again.el.querySelector('#files-full')?.textContent).toContain('the most it may hold');
    expect(again.el.querySelector('#file-add-open')).toBeNull();
  });

  it('checks the name and the size as the server does', () => {
    expect(fileProblem({ name: 'report.pdf', size: 10 }, 100)).toBeNull();
    expect(fileProblem({ name: 'gnp\u202Eexe.pdf', size: 10 }, 100)).toContain('no invisible character');
    expect(fileProblem({ name: 'a/b', size: 10 }, 100)).not.toBeNull();
    expect(fileProblem({ name: 'empty.txt', size: 0 }, 100)).toBe('empty.txt is empty. Choose another file.');
    expect(fileSize(1)).toBe('1 byte');
    expect(fileSize(1536)).toBe('1.5 kB');
    expect(fileSize(10 * MIB)).toBe('10 MB');
  });

  it('is drawn in "Files and links", before the links', async () => {
    const fake = new FakeFiles();
    fake.list.items = [file('1')];
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: CollabApi, useValue: fake }] });
    const fixture = TestBed.createComponent(CiFiles);
    fixture.componentRef.setInput('ciId', '1');
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('h2')?.textContent).toBe('Files and links');
    expect(el.querySelector('#files-table')?.textContent).toContain('file-1.pdf');
    expect(el.textContent).toContain('No web links are recorded.');
  });
});
