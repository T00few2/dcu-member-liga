import '@testing-library/jest-dom';

// Node 25+ has its own global localStorage, which is undefined without --localstorage-file
// and hides the one from jsdom. Put jsdom's back.
const { jsdom } = globalThis as { jsdom?: { window: Window } };
if (jsdom && !globalThis.localStorage) {
    Object.defineProperty(globalThis, 'localStorage', {
        value: jsdom.window.localStorage,
        configurable: true,
        writable: true,
    });
}
