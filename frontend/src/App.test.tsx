import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import App from './App'

test('muestra el subtítulo traducido', () => {
  render(<App />)
  expect(
    screen.getByText('Separa una canción en pistas y practica tocando por encima'),
  ).toBeInTheDocument()
})
