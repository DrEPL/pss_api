import json

def main():
    path = r'C:\Users\DELL 7520\.gemini\antigravity\brain\81aed890-c746-4df7-9868-a165f1aae82f\.system_generated\steps\282\output.txt'
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    
    collection = data['collection']
    items = collection['item']
    
    for item in items:
        if 'event' in item:
            for event in item['event']:
                if 'script' in event and 'exec' in event['script']:
                    new_exec = []
                    for line in event['script']['exec']:
                        # "var data = pm.response.json();" -> "var jsonData = pm.response.json();"
                        if "var data = pm.response.json();" in line:
                            new_exec.append("    var jsonData = pm.response.json();")
                        elif "data.access_token" in line:
                            new_exec.append(line.replace("data.access_token", "jsonData.data.access_token"))
                        elif "data.pnr" in line:
                            new_exec.append(line.replace("data.pnr", "jsonData.data.pnr"))
                        elif "pm.expect(data).to.be.an('array');" in line:
                            new_exec.append("    pm.expect(jsonData.data).to.be.an('array');")
                        else:
                            new_exec.append(line)
                    event['script']['exec'] = new_exec

    # Instead of sending via MCP manually, maybe we can save the updated collection locally.
    with open('updated_collection.json', 'w', encoding='utf-8') as f:
        json.dump(collection, f, indent=2)

    print("Updated collection saved to updated_collection.json")

if __name__ == "__main__":
    main()
