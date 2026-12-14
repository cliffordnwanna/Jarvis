// What the activity line says while a tool runs ("Checking your calendar") and the short noun in the "Used ..." line under a reply
// (UI pass C1). The server sends tool NAMES only. Pure; unit-tested with node.

const LABELS: Record<string, [doing: string, noun: string]> = {
  get_world_state: ['Checking the time, place and weather', 'Weather & location'],
  send_nudge: ['Sending a nudge', 'Nudge'],
  get_goals: ['Checking your goals', 'Goals'],
  manage_goal: ['Updating a goal', 'Goals'],
  web_search: ['Searching the web', 'Web'],
  package_version: ['Checking the package registries', 'Package registries'],
  get_exchange_rate: ['Checking the exchange rate', 'Exchange rate'],
  calculate: ['Calculating', 'Calculator'],
  time_math: ['Working out the time', 'Time'],
  plan_departure: ['Planning when to leave', 'Departure'],
  create_timer: ['Setting a timer', 'Timer'],
  hybrid_search_notes_tool: ['Searching your notes', 'Notes'],
  add_person: ['Updating your people', 'People'],
  add_note_for_person: ['Updating your people', 'People'],
  update_person_tool: ['Updating your people', 'People'],
  find_nearby_places: ['Finding places nearby', 'Places'],
  search_place_by_name: ['Finding the place', 'Places'],
  set_named_location: ['Saving a place', 'Places'],
  get_route_and_traffic: ['Checking the route and traffic', 'Route'],
  check_traffic_to_saved_location: ['Checking the route and traffic', 'Route'],
  create_reminder: ['Setting a reminder', 'Reminder'],
  search_my_memory: ['Checking what I remember', 'Memory'],
  save_to_memory: ['Remembering that', 'Memory'],
  read_memory_file_tool: ['Checking what I remember', 'Memory'],
  update_memory_file_tool: ['Updating what I remember', 'Memory'],
  append_to_memory_file_tool: ['Updating what I remember', 'Memory'],
  create_memory_file_tool: ['Updating what I remember', 'Memory'],
  portfolio_read: ['Reading your portfolio', 'LivePortfolio'],
  gmail_search: ['Reading your email', 'Email'],
  gmail_read: ['Reading your email', 'Email'],
  gmail_compose_link: ['Drafting an email', 'Email'],
  calendar_list: ['Checking your calendar', 'Calendar'],
  calendar_create_event: ['Updating your calendar', 'Calendar'],
  calendar_update_event: ['Updating your calendar', 'Calendar'],
  drive_search: ['Searching your Drive', 'Drive'],
  drive_read: ['Reading from your Drive', 'Drive'],
  drive_list_folder: ['Looking in your Drive folder', 'Drive'],
  drive_recent: ['Checking your recent files', 'Drive'],
  drive_create_doc: ['Preparing a Google Doc', 'Drive'],
  drive_create_sheet: ['Preparing a Google Sheet', 'Drive'],
  drive_append_sheet: ['Updating your sheet', 'Drive'],
  connected_account: ['Checking your connections', 'Connections'],
  notes_add: ['Preparing a note', 'Notes'],
  notes_append: ['Updating a note', 'Notes'],
  notes_recent: ['Checking your notes', 'Notes'],
  notes_find: ['Searching your notes', 'Notes'],
  notes_read: ['Reading a note', 'Notes'],
}

export function toolLabel(name: string): { doing: string; noun: string } {
  const known = LABELS[name]
  if (known) return { doing: known[0], noun: known[1] }
  const words = (name || '').replace(/_tool$/, '').replace(/_/g, ' ').trim()
  return { doing: 'Working on it', noun: words ? words.charAt(0).toUpperCase() + words.slice(1) : 'Tool' }
}

/** "Used Calendar · Email": each kind once, in the order first used. Empty when no tool ran. */
export function usedLine(names: string[]): string {
  const nouns: string[] = []
  for (const n of names) { const noun = toolLabel(n).noun; if (!nouns.includes(noun)) nouns.push(noun) }
  return nouns.length ? `Used ${nouns.join(' · ')}` : ''
}
