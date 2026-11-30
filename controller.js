// A clearly isolated simulator. No credentials, real commands or network requests.
export class DemoController {
  #state = { power: false, room: 12.5, target: 20, fuel: 78, mode: 'demo' };
  async read() { return {...this.#state}; }
  async setPower(value) { if(typeof value !== 'boolean') throw new TypeError('Ungültiger Schaltzustand'); this.#state.power=value; return this.read(); }
  async setTarget(value) { if(!Number.isInteger(value)||value<5||value>35) throw new RangeError('Demo: 5 bis 35 °C'); this.#state.target=value; return this.read(); }
}
// Future LiveController must implement read(), setPower(), setTarget(). It must
// use authorized device access, respect all manufacturer safety restrictions,
// and report actual device acknowledgements, never optimistic simulated values.
