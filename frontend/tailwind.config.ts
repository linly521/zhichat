/** @type {import('tailwindcss').Config} */
export default {
  darkMode: ['class', '[data-theme="dark"]'],
  content: [
    './app/**/*.{js,ts,jsx,tsx,mdx}',
    './components/**/*.{js,ts,jsx,tsx,mdx}'
  ],
  theme: {
    extend: {
      colors: {
        brand: '#4F46E5',
        accent: '#06B6D4',
        'chat-user': '#e0f2fe',
        'chat-ai': '#f5f5f5',
        'chat-tool': '#fef3c7'
      }
    }
  },
  plugins: []
}
