import os

# Searcharr Settings — https://github.com/toddrob99/searcharr

# --- Bot Auth ---
searcharr_password = os.environ.get("MEDIA_PASS", "mediastack2026")
searcharr_admin_password = os.environ.get("MEDIA_PASS", "mediastack2026")
searcharr_language = "en-us"
searcharr_start_command_aliases = ["start"]
searcharr_help_command_aliases = ["help"]
searcharr_users_command_aliases = ["users"]

# --- Telegram ---
tgram_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")

# --- Sonarr ---
sonarr_enabled = True
sonarr_url = os.environ.get("SONARR_URL", "http://sonarr:8989")
sonarr_api_key = os.environ.get("SONARR_API_KEY", "")
sonarr_quality_profile_id = [4]
sonarr_add_monitored = True
sonarr_search_on_add = True
sonarr_tag_with_username = True
sonarr_forced_tags = []
sonarr_allow_user_to_select_tags = False
sonarr_user_selectable_tags = []
sonarr_series_command_aliases = ["series"]
sonarr_series_paths = []
sonarr_season_monitor_prompt = False

# --- Radarr ---
radarr_enabled = True
radarr_url = os.environ.get("RADARR_URL", "http://radarr:7878")
radarr_api_key = os.environ.get("RADARR_API_KEY", "")
radarr_quality_profile_id = [4]
radarr_add_monitored = True
radarr_search_on_add = True
radarr_tag_with_username = True
radarr_forced_tags = []
radarr_allow_user_to_select_tags = False
radarr_user_selectable_tags = []
radarr_min_availability = "released"
radarr_movie_command_aliases = ["movie"]
radarr_movie_paths = []

# --- Readarr (disabled) ---
readarr_enabled = False
readarr_url = ""
readarr_api_key = ""
readarr_quality_profile_id = []
readarr_metadata_profile_id = []
readarr_add_monitored = True
readarr_search_on_add = True
readarr_tag_with_username = True
readarr_forced_tags = []
readarr_allow_user_to_select_tags = False
readarr_user_selectable_tags = []
readarr_book_command_aliases = ["book"]
readarr_book_paths = []
