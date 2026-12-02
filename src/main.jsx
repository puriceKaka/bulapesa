import React from 'react';
import { createRoot } from 'react-dom/client';
import '../styles.css';
import App from './App.jsx';

createRoot(document.getElementById('root')).render(<App />);

if (!import.meta.env.DEV && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
}
