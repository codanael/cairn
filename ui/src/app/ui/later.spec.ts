import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { after, Debounce, debounced, focusWhenDrawn, pause, whenDrawn } from './later';

afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = '';
});

@Component({ selector: 'app-typing', template: '' })
class Typing {
  readonly typing = debounced(250);
}

describe('later', () => {
  it('whenDrawn runs after the current task, not during it', () => {
    vi.useFakeTimers();
    const run = vi.fn();
    whenDrawn(run);
    expect(run).not.toHaveBeenCalled();
    vi.runAllTimers();
    expect(run).toHaveBeenCalledTimes(1);
  });

  it('focusWhenDrawn focuses an element added after the call, by id or by a finder', () => {
    vi.useFakeTimers();
    focusWhenDrawn('later-a');
    focusWhenDrawn(() => document.querySelector<HTMLElement>('#later-b'));
    document.body.innerHTML = '<button id="later-a"></button>';
    vi.runAllTimers();
    expect(document.activeElement?.id).toBe('later-a');
    document.body.innerHTML += '<button id="later-b"></button>';
    focusWhenDrawn(() => document.querySelector<HTMLElement>('#later-b'));
    vi.runAllTimers();
    expect(document.activeElement?.id).toBe('later-b');
  });

  it('focusWhenDrawn does nothing when the element is gone', () => {
    vi.useFakeTimers();
    focusWhenDrawn('missing');
    expect(() => vi.runAllTimers()).not.toThrow();
  });

  it('after runs once after the delay, and its cancel stops it', () => {
    vi.useFakeTimers();
    const run = vi.fn();
    const kept = vi.fn();
    const cancel = after(1000, run);
    after(1000, kept);
    vi.advanceTimersByTime(999);
    cancel();
    vi.advanceTimersByTime(10);
    expect(run).not.toHaveBeenCalled();
    expect(kept).toHaveBeenCalledTimes(1);
  });

  it('pause resolves after the delay', async () => {
    vi.useFakeTimers();
    let done = false;
    const waiting = pause(500).then(() => (done = true));
    await vi.advanceTimersByTimeAsync(499);
    expect(done).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    await waiting;
    expect(done).toBe(true);
  });

  it('Debounce runs only the last call, once the calls stop', () => {
    vi.useFakeTimers();
    const debounce = new Debounce(250);
    const calls: string[] = [];
    debounce.run(() => calls.push('a'));
    vi.advanceTimersByTime(200);
    debounce.run(() => calls.push('ab'));
    vi.advanceTimersByTime(249);
    expect(calls).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(calls).toEqual(['ab']);
    debounce.run(() => calls.push('abc'));
    debounce.cancel();
    vi.runAllTimers();
    expect(calls).toEqual(['ab']);
  });

  it('debounced is cancelled when its component is destroyed', () => {
    vi.useFakeTimers();
    const fixture = TestBed.createComponent(Typing);
    const run = vi.fn();
    fixture.componentInstance.typing.run(run);
    fixture.destroy();
    vi.runAllTimers();
    expect(run).not.toHaveBeenCalled();
  });
});
