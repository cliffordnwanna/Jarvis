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
("add a goal to run a half marathon","manage_goal"),("save this place as my gym","set_named_location"),("what are my goals","get_goals"),("nudge me about the report","send_nudge")]
async def main():
    miss=0
    for q,t in S:
        n=await registry.select_tool_names(q); ok=t in n; miss+=not ok
        print(("ok   " if ok else "MISS ")+t.ljust(26)+f"[{len(n)}] "+q)
    print("misses:",miss,"of",len(S))
asyncio.run(main())

