-- Migration 007: Add multimodal settings and failover recovery flags to app_settings
INSERT INTO app_settings (key, value, description) VALUES
('enable_voice_messaging', 'false', 'Operational status of WhatsApp voice/audio message processing'),
('config_enable_voice_messaging', 'false', 'Admin configured baseline for voice processing (persists across failovers)'),
('enable_crop_image_diagnosis', 'false', 'Operational status of crop photo disease diagnosis'),
('config_enable_crop_image_diagnosis', 'false', 'Admin configured baseline for crop photo diagnosis'),
('gemini_circuit_breaker_active', 'false', 'Flag indicating active failover status due to Gemini rate limits')
ON CONFLICT (key) DO NOTHING;
