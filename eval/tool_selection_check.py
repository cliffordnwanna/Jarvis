"""Online check (uses real embeddings, costs well under a cent): does the per-turn tool selection offer the right tool for typical messages of every tool type?
Run from the repo root with OPENAI_API_KEY in .env:  python eval/tool_selection_check.py"""
import asyncio,sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv; load_dotenv()
from backend.tools import registry
S=[("set a timer for ten minutes for the pasta","create_timer"),("remind me to call the bank tomorrow at 9am","create_reminder"),
("find a good mechanic near me","find_nearby_places"),("how long to get to Ikeja City Mall from here","get_route_and_traffic"),
("what is 15 percent of 240","calculate"),("convert 50 dollars to naira","get_exchange_rate"),
("I just moved to Abuja, update my location","update_memory_file_tool"),("my friend Tunde is an electrician, remember that","add_note_for_person"),
("my friend Tunde is an electrician, remember that","add_person"),("remember that I prefer window seats on flights","save_to_memory"),
("start tracking a new project called Atlas for procurement","create_memory_file_tool"),("rename Dalia to Dalya","update_person_tool"),
("what's the weather like right now","get_world_state"),("search the web for the latest news about Lagos traffic","web_search"),
("add a goal to run a half marathon","manage_goal"),("save this place as my gym","set_named_location"),("what are my goals","get_goals"),("nudge me about the report","send_nudge"),
# Second set: everyday phrasing written after the selector, avoiding the words used in registry.HINTS / TRIGGERS where possible.
("ping me when the jollof is ready, around fifteen minutes","create_timer"),("don't let me forget the light bill on Friday morning","create_reminder"),
("any chop spot close to my office","find_nearby_places"),("how bad is third mainland this evening","get_route_and_traffic"),
("Obi is actually spelt Obiora, fix that","update_person_tool"),("keep that in mind for later please","save_to_memory"),
("what's a hundred pounds in naira today","get_exchange_rate"),("Chidi just started at Access Bank","add_note_for_person"),
("I've quit my job at the bank","update_memory_file_tool"),("is it going to rain this evening","get_world_state"),
# Google tools (run with GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET set so the tools exist).
("find my latest email from Tunde","gmail_search"),("did I get anything from the bank in my inbox","gmail_search"),("any unread mail this week","gmail_search"),
("check my gmail for the flight confirmation","gmail_search"),("open that email and tell me what it says","gmail_read"),
("draft an email to Ada about the invoice","gmail_compose_link"),("write a message to my landlord about the leak","gmail_compose_link"),
("what's on my calendar tomorrow","calendar_list"),("am I free on Friday afternoon","calendar_list"),("what meetings do I have this week","calendar_list"),
("what do I have scheduled for Monday","calendar_list"),("put a dentist appointment in my calendar for Thursday at 3pm","calendar_create_event"),
("schedule a call with Chidi next Tuesday at 10","calendar_create_event"),("move my 2pm meeting to 4pm","calendar_update_event"),
("reschedule the standup to Wednesday","calendar_update_event"),("find the doc named project plan","drive_search"),
("where is my budget spreadsheet in google drive","drive_search"),("look in my drive for the lease agreement","drive_search"),
("open that document and summarise it","drive_read"),("what does the sheet say about Q3","drive_read"),
# Explicit search intent (2026-12-14: "I can't check the internet"): web_search must always be offered, including as a short follow-up turn.
("Check the internet and find the location of eritville","web_search"),("look up who won the Lagos marathon this year","web_search"),
("find the opening hours of the national museum online","web_search"),("can you google the price of the new iPhone","web_search"),
("ok then check the internet for it","web_search")]
async def main():
    miss=0
    for q,t in S:
        n=await registry.select_tool_names(q); ok=(not n) or t in n; miss+=not ok      # [] = every tool offered (short follow-ups)
        print(("ok   " if ok else "MISS ")+t.ljust(26)+f"[{len(n)}] "+q)
    print("misses:",miss,"of",len(S))
asyncio.run(main())

