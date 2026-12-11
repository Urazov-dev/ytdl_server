"""Quality presets offered on the page and the yt-dlp options behind each one.

Layer: domain (data only). Exports: QUALITY, DEFAULT_QUALITY.
compat: H.264 + AAC in MP4 - plays everywhere (phone, TV, Telegram); YouTube gives H.264 up to 1080p.
max:    best available (4K, VP9/AV1, Opus) in MKV.
Labels are shown on the page as is (Russian). The adapter deep-copies "opts" before use;
never mutate them in place.
"""

QUALITY = {
    "compat": {
        "label": "MP4 до 1080p (открывается везде)",
        "opts": {
            "format": "bv*+ba/b",
            "format_sort": ["vcodec:h264", "res:1080", "acodec:m4a"],
            "merge_output_format": "mp4",
        },
    },
    "720": {
        "label": "MP4 до 720p (меньше размер)",
        "opts": {
            "format": "bv*+ba/b",
            "format_sort": ["vcodec:h264", "res:720", "acodec:m4a"],
            "merge_output_format": "mp4",
        },
    },
    "max": {"label": "Максимум (до 4K, MKV)", "opts": {"format": "bv*+ba/b", "merge_output_format": "mkv"}},
    "mp3": {
        "label": "Только звук MP3",
        "opts": {
            "format": "ba/b",
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}],
        },
    },
    "m4a": {
        "label": "Только звук M4A (без перекодирования)",
        "opts": {
            "format": "ba[ext=m4a]/ba/b",
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "m4a"}],
        },
    },
}
DEFAULT_QUALITY = "compat"
