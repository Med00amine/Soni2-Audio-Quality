// Plays the book as a reader would: clip after clip, in the book's own order.

export class Player {
  /** `source(audio)` gives its address; `onend` is called when the loaded section is over. */
  constructor({ source, onunit, onstate, onend }) {
    Object.assign(this, { source, onunit, onstate, onend });
    this.audio = new Audio();
    this.audio.preload = 'auto';
    this.queue = [];
    this.at = 0;
    this.stop = null;
    this.rate = 1;
    this.audio.addEventListener('play', () => { this.onstate(true); this.watch(); });
    this.audio.addEventListener('pause', () => this.onstate(false));
    this.audio.addEventListener('ended', () => { if (this.audio.ended) this.advance(); });
    this.turn = 0;
  }

  get playing() { return !this.audio.paused; }

  get clip() { return this.queue[this.at] || null; }

  /** How far into the current clip, in milliseconds. */
  get inside() { return this.clip ? Math.max(0, this.audio.currentTime * 1000 - this.clip.begin) : 0; }

  /** The clips of a section, in order: `{unit, audio, begin, end, start}`. */
  load(queue, at = 0) {
    this.turn += 1;
    this.audio.pause();
    this.queue = queue;
    this.at = at;
    this.stop = null;
    this.fresh = true;
  }

  async seek(audio, ms, turn) {
    const address = this.source(audio);
    if (this.address !== address) {
      this.address = address;
      this.audio.src = address;
      await new Promise((resolve) => {
        this.audio.addEventListener('loadedmetadata', resolve, { once: true });
        this.audio.addEventListener('error', resolve, { once: true });
      });
    }
    // While it was loading something else may have been asked for.
    if (turn !== this.turn) return;
    this.audio.currentTime = ms / 1000;
    this.audio.playbackRate = this.rate;
  }

  /** Read on from a unit of the loaded section. */
  async from(position, offset = 0, play = true) {
    const turn = ++this.turn;
    this.stop = null;
    this.fresh = false;
    this.at = Math.max(0, Math.min(position, this.queue.length - 1));
    if (!this.clip) return;
    this.onunit(this.clip);
    this.audio.pause();
    await this.seek(this.clip.audio, this.clip.begin + offset, turn);
    if (turn === this.turn && play) await this.start();
  }

  /** Play only this stretch, whatever the clips say. */
  async stretch(audio, begin, end) {
    const turn = ++this.turn;
    this.audio.pause();
    await this.seek(audio, begin, turn);
    if (turn !== this.turn) return;
    this.stop = end;
    this.fresh = false;
    await this.start();
  }

  async start() {
    try {
      await this.audio.play();
    } catch (error) {
      // A new order arriving before this one starts is not a fault.
      if (error.name !== 'AbortError') this.onstate(false, 'Este audio no se puede reproducir.');
    }
  }

  toggle() {
    if (this.playing) this.audio.pause();
    else if (this.stop !== null || this.fresh) this.from(this.at);
    else this.start();
  }

  pause() { this.audio.pause(); }

  speed(rate) {
    this.rate = rate;
    this.audio.playbackRate = rate;
  }

  watch() {
    cancelAnimationFrame(this.frame);
    const look = () => {
      if (!this.playing) return;
      const ms = this.audio.currentTime * 1000;
      if (this.stop !== null) {
        if (ms >= this.stop) this.audio.pause();
      } else if (this.clip && ms >= this.clip.end) this.advance();
      this.frame = requestAnimationFrame(look);
    };
    look();
    // A page in the background gets no frames; the audio's own clock goes on.
    this.audio.ontimeupdate = () => { if (document.hidden) look(); };
  }

  advance() {
    if (this.stop !== null) {
      this.audio.pause();
      return;
    }
    const before = this.clip;
    const after = this.queue[this.at + 1];
    if (!after) {
      this.audio.pause();
      this.onend();
      return;
    }
    this.at += 1;
    this.onunit(after);
    // Clips that touch are one voice: moving the needle between them would be heard.
    if (after.audio !== before.audio || Math.abs(after.begin - before.end) > 60) this.from(this.at);
  }

  close() {
    this.turn += 1;
    cancelAnimationFrame(this.frame);
    this.audio.pause();
    this.audio.removeAttribute('src');
    this.audio.load();
  }
}
