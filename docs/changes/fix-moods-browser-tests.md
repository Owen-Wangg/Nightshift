### Fixed (Chromium tests)
- The two moods Chromium tests (`test_office_browser_m_moods.py`) pin the ambience module on daytime. In the evening the night lighting tinted the cheek pixels, so the tests timed out. The moods module itself was not wrong.
