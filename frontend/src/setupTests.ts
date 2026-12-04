import '@testing-library/jest-dom/vitest'

// jsdom has no canvas implementation; waveforms simply skip drawing.
HTMLCanvasElement.prototype.getContext = (() => null) as typeof HTMLCanvasElement.prototype.getContext
