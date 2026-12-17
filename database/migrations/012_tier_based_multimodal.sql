-- ============================================================================
-- 012: Remove Retired Global Multimodal Flags from app_settings
-- ============================================================================
-- Voice messaging and crop image diagnosis are now gated in backend code by
-- user tier (Free: none, Pro: voice, Ultra & FPOHead: voice + image) and
-- Gemini availability.

DELETE FROM public.app_settings
WHERE key IN (
    'enable_voice_messaging',
    'config_enable_voice_messaging',
    'enable_crop_image_diagnosis',
    'config_enable_crop_image_diagnosis'
);
