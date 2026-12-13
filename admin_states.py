from aiogram.fsm.state import State, StatesGroup

class AdminControl(StatesGroup):
    waiting_input = State()
    announce_confirm = State()
    report_search = State()
    role_input = State()
    audit_search = State()
