import { useTranslation } from 'react-i18next'
import './i18n'

function App() {
  const { t } = useTranslation()

  return (
    <main>
      <h1>{t('app.title')}</h1>
      <p>{t('app.subtitle')}</p>
    </main>
  )
}

export default App
