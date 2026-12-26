import { useTranslation } from 'react-i18next'
import type { TrackMix } from '../audio'
import { trackColor } from './tracks'
import { Waveform } from './Waveform'

interface Props {
  name: string
  mix: TrackMix
  audible: boolean
  peaks: number[] | undefined
  onMute: () => void
  onSolo: () => void
  onVolume: (v: number) => void
  onSeek: (fraction: number) => void
}

export function TrackRow({ name, mix, audible, peaks, onMute, onSolo, onVolume, onSeek }: Props) {
  const { t } = useTranslation()
  const label = t(`tracks.${name}`, { defaultValue: name })
  const color = trackColor(name)
  const volumeText = `${Math.round(mix.volume * 100)} %`
  return (
    <li className={`track${audible ? '' : ' silent'}`} style={{ '--track-color': color } as React.CSSProperties} data-track={name}>
      <div className="track-controls">
        <span className="track-name">{label}</span>
        <button
          type="button"
          className="toggle mute"
          aria-pressed={mix.muted}
          aria-label={t('mixer.mute', { track: label })}
          onClick={onMute}
        >
          M
        </button>
        <button
          type="button"
          className="toggle solo"
          aria-pressed={mix.soloed}
          aria-label={t('mixer.solo', { track: label })}
          onClick={onSolo}
        >
          S
        </button>
        <div className="volume-row">
          <span className="volume-label" aria-hidden="true">
            {t('mixer.volumeShort')}
          </span>
          <input
            type="range"
            className="volume"
            min={0}
            max={1}
            step={0.01}
            value={mix.volume}
            aria-label={t('mixer.volume', { track: label })}
            aria-valuetext={volumeText}
            onChange={(e) => onVolume(Number(e.target.value))}
          />
          <span className="volume-value" aria-hidden="true">
            {volumeText}
          </span>
        </div>
      </div>
      <Waveform
        peaks={peaks}
        color={color}
        dimmed={!audible}
        label={t('mixer.waveform', { track: label })}
        onSeek={onSeek}
      />
    </li>
  )
}
