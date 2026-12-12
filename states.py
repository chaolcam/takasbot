from aiogram.fsm.state import State, StatesGroup

class UploadState(StatesGroup):
    waiting_for_main_category = State()
    waiting_for_category = State()
    waiting_for_media = State()

class DownloadState(StatesGroup):
    waiting_for_main_category = State()
    waiting_for_type = State()
    waiting_for_category = State()
    waiting_for_amount = State()

class SupportState(StatesGroup):
    waiting_for_message = State()

class ReportState(StatesGroup):
    waiting_for_reason = State()

class TakedownState(StatesGroup):
    waiting_for_details = State()
