import { Component, type ErrorInfo, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

function Fallback({ onBack }: { onBack: () => void }) {
  const { t } = useTranslation()
  return (
    <div className="notice" role="alert">
      <h2>{t('common.errorTitle')}</h2>
      <p>{t('common.errorBody')}</p>
      <button type="button" className="btn primary" onClick={onBack}>
        {t('common.back')}
      </button>
    </div>
  )
}

interface State {
  failed: boolean
}

/** Catches render errors so a bug in one screen does not blank the whole app. */
export class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { failed: false }

  static getDerivedStateFromError(): State {
    return { failed: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(error, info.componentStack)
  }

  private back = () => {
    window.location.hash = '#/'
    this.setState({ failed: false })
  }

  render() {
    return this.state.failed ? <Fallback onBack={this.back} /> : this.props.children
  }
}
