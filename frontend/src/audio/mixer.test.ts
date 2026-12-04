import { describe, expect, it } from 'vitest'
import { effectiveGains } from './mixer'

const t = (volume: number, muted = false, soloed = false) => ({ volume, muted, soloed })

describe('effectiveGains', () => {
  it('uses the volume when nothing is muted or soloed', () => {
    expect(effectiveGains({ bass: t(0.5), drums: t(1) })).toEqual({ bass: 0.5, drums: 1 })
  })

  it('silences muted tracks', () => {
    expect(effectiveGains({ bass: t(1, true), drums: t(1) })).toEqual({ bass: 0, drums: 1 })
  })

  it('keeps only soloed tracks when any is soloed, several at once', () => {
    const gains = effectiveGains({ bass: t(1, false, true), drums: t(0.8, false, true), vocals: t(1) })
    expect(gains).toEqual({ bass: 1, drums: 0.8, vocals: 0 })
  })

  it('lets mute win over solo', () => {
    expect(effectiveGains({ bass: t(1, true, true), drums: t(1) })).toEqual({ bass: 0, drums: 0 })
  })

  it('never returns negative gains', () => {
    expect(effectiveGains({ bass: t(-1) })).toEqual({ bass: 0 })
  })
})
