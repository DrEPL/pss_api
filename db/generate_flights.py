import random
import os

airlines = {
    'ET': {'hub': 'ADD', 'dest': ['NBO', 'KGL', 'DXB', 'JNB', 'CDG', 'LHR', 'JFK']},
    'KQ': {'hub': 'NBO', 'dest': ['ADD', 'DAR', 'EBB', 'JNB', 'DXB', 'LHR', 'CDG']},
    'AT': {'hub': 'CMN', 'dest': ['CDG', 'JFK', 'TUN', 'ALG', 'DKR', 'ABJ', 'DXB']},
    'KP': {'hub': 'LFW', 'dest': ['ABJ', 'ACC', 'LOS', 'COO', 'DKR', 'BKO', 'OUA']},
    'HC': {'hub': 'DKR', 'dest': ['CDG', 'CMN', 'ABJ', 'BKO', 'JFK']},
    'HF': {'hub': 'ABJ', 'dest': ['DKR', 'LFW', 'ACC', 'LOS', 'CDG']},
    'WB': {'hub': 'KGL', 'dest': ['NBO', 'EBB', 'DAR', 'JNB', 'LHR', 'DXB', 'CDG']},
    'MS': {'hub': 'CAI', 'dest': ['DXB', 'LHR', 'CDG', 'JFK', 'NBO', 'ADD', 'CMN']}
}

aircraft_map = {
    '777': (1, 298, 42, 48, 8),
    '788': (2, 216, 30, 42, 8),
    '320': (3, 148, 12, 20, 0),
    '738': (4, 162, 0, 12, 0),
    '333': (5, 238, 30, 22, 0),
    '223': (6, 110, 0, 20, 0),
    'E90': (7, 84, 0, 16, 0)
}

long_haul = ['777', '788', '333']
short_haul = ['320', '738', '223', 'E90']

def get_aircraft(origin, dest):
    if dest in ['JFK', 'CDG', 'LHR', 'DXB'] or origin in ['JFK', 'CDG', 'LHR', 'DXB']:
        return random.choice(long_haul)
    return random.choice(short_haul)

sql = "-- 50+ African flights\n"
sql += "INSERT INTO flights (\n"
sql += "    flight_number, airline_code, origin, destination, departure_time, arrival_time, aircraft_id,\n"
sql += "    eco_capacity, eco_available, eco_base_price,\n"
sql += "    premium_eco_capacity, premium_eco_available, premium_eco_base_price,\n"
sql += "    biz_capacity, biz_available, biz_base_price,\n"
sql += "    first_capacity, first_available, first_base_price\n"
sql += ") VALUES\n"

values = []
flight_counter = 100

for _ in range(55):
    al = random.choice(list(airlines.keys()))
    hub = airlines[al]['hub']
    dest = random.choice(airlines[al]['dest'])
    
    if random.choice([True, False]):
        origin, destination = hub, dest
    else:
        origin, destination = dest, hub
        
    ac_code = get_aircraft(origin, destination)
    ac_id, eco_cap, prem_cap, biz_cap, first_cap = aircraft_map[ac_code]
    
    days_out = random.randint(1, 30)
    hours_out = random.randint(0, 23)
    duration_hours = random.randint(2, 14)
    
    dep_interval = f"NOW() + INTERVAL '{days_out} days {hours_out} hours'"
    arr_interval = f"NOW() + INTERVAL '{days_out} days {hours_out + duration_hours} hours'"
    
    flight_num = f"{al}{flight_counter}"
    flight_counter += 1
    
    base_eco_price = random.randint(150, 400) * 656
    base_prem_price = base_eco_price * 1.5 if prem_cap > 0 else 0
    base_biz_price = base_eco_price * 3 if biz_cap > 0 else 0
    base_first_price = base_eco_price * 6 if first_cap > 0 else 0
    
    eco_avail = random.randint(int(eco_cap*0.5), eco_cap)
    prem_avail = random.randint(int(prem_cap*0.5), prem_cap) if prem_cap > 0 else 0
    biz_avail = random.randint(int(biz_cap*0.5), biz_cap) if biz_cap > 0 else 0
    first_avail = random.randint(int(first_cap*0.5), first_cap) if first_cap > 0 else 0
    
    values.append(f"    ('{flight_num}', '{al}', '{origin}', '{destination}', {dep_interval}, {arr_interval}, {ac_id}, {eco_cap}, {eco_avail}, {base_eco_price:.2f}, {prem_cap}, {prem_avail}, {base_prem_price:.2f}, {biz_cap}, {biz_avail}, {base_biz_price:.2f}, {first_cap}, {first_avail}, {base_first_price:.2f})")

sql += ",\n".join(values) + "\nON CONFLICT DO NOTHING;\n"

# Replace inside init.sql
init_file = "d:/PROJECTS/pss_api/db/init.sql"
with open(init_file, "r", encoding="utf-8") as f:
    content = f.read()

# find the sample flights insertion and replace it
start_marker = "-- Sample flights"
end_marker = "ON CONFLICT DO NOTHING;"

start_idx = content.find(start_marker)
if start_idx != -1:
    end_idx = content.find(end_marker, start_idx) + len(end_marker)
    new_content = content[:start_idx] + sql + content[end_idx:]
    with open(init_file, "w", encoding="utf-8") as f:
        f.write(new_content)
    print("Successfully replaced flights in init.sql")
else:
    print("Marker not found in init.sql")
