import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

const securityHeaders = {
    'Content-Security-Policy':
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'",
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'strict-origin-when-cross-origin',
    'Permissions-Policy':
        'camera=(), microphone=(), geolocation=(), payment=(), usb=()',
};

export default defineConfig({
    base: '/',
    plugins: [react()],
    server: {
        host: 'localhost',
        port: 5173,
        strictPort: true,
        proxy: {
            '/api': {
                target: 'http://127.0.0.1:8000',
                changeOrigin: false,
            },
        },
    },
    preview: {
        port: 4173,
        strictPort: true,
        headers: securityHeaders,
    },
    test: {
        environment: 'jsdom',
        setupFiles: './src/test/setup.ts',
        restoreMocks: true,
        clearMocks: true,
    },
});
