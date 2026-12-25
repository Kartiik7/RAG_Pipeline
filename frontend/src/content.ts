export const APP_NAME = 'Document Intelligence Platform';

export const PRODUCT_NOTICE = [
    'Version 1 supports English and text-based PDFs.',
    'Each question is answered on its own; there is no conversation memory.',
    'This is a free-tier demo. Content sent for answering may be processed by an external AI provider that can use it to improve its products. Do not upload confidential material.',
    'Guest data is temporary and deleted after a short time.',
];

export const AUTH_ERROR_MESSAGES: Record<string, string> = {
    authentication_failed: 'Sign-in could not be completed. Please try again.',
    access_denied:
        'Sign-in was cancelled. You can try again whenever you are ready.',
    service_unavailable:
        'Sign-in is temporarily unavailable. Please try again.',
};
