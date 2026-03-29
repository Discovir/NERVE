"""
consumers/emg_consumer.py
--------------------------
AsyncWebsocketConsumer that joins the "emg_stream" channel group and
forwards every EMG sample broadcast by the serial reader thread to the
connected browser client.
"""

import json
from channels.generic.websocket import AsyncWebsocketConsumer

GROUP_NAME = "emg_stream"


class EMGConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        await self.channel_layer.group_add(GROUP_NAME, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard(GROUP_NAME, self.channel_name)

    # Called by the channel layer when serial_reader broadcasts a sample
    async def emg_sample(self, event):
        await self.send(text_data=json.dumps(event["data"]))
