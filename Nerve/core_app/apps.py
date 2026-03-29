from django.apps import AppConfig


class SerialAppConfig(AppConfig):
    name = "core_app"
    verbose_name = "EMG Serial App"

    def ready(self):
        """
        Auto-start the serial reader when the Django process is ready.
        Guarded by RUN_MAIN to avoid double-start with the dev reloader.
        """
        import os
        from django.conf import settings
        from core_app import serial_reader

        # Only start in the main worker process, not the reloader watchdog
        if os.environ.get("RUN_MAIN") != "true" and not settings.DEBUG:
            serial_reader.start(settings.SERIAL_PORT, settings.SERIAL_BAUD)
