import requests
import urllib.parse

def send_whatsapp_alert(phone: str, apikey: str, message: str) -> bool:
    """
    Sends a formatted text message to a WhatsApp number or group via the CallMeBot API.
    Ref: https://www.callmebot.com/blog/free-api-whatsapp-messages/
    """
    if not phone or not apikey or "your_whatsapp" in phone or "your_whatsapp" in apikey:
        print("[!] WhatsApp: Missing phone or API key. Skipping alert dispatch.")
        return False

    # CallMeBot WhatsApp API:
    # GET https://api.callmebot.com/whatsapp.php?phone=[phone]&text=[text]&apikey=[apikey]
    encoded_message = urllib.parse.quote(message)
    url = f"https://api.callmebot.com/whatsapp.php?phone={phone}&text={encoded_message}&apikey={apikey}"

    print(f"[*] WhatsApp: Sending alert to {phone}...")
    try:
        response = requests.get(url, timeout=12)
        if response.status_code == 200:
            print("[+] WhatsApp alert dispatched successfully.")
            return True
        else:
            print(f"[!] WhatsApp alert failed. Status code: {response.status_code}, Response: {response.text}")
            return False
    except Exception as e:
        print(f"[!] Exception occurred while sending WhatsApp alert: {e}")
        return False

def format_whatsapp_signal(card: dict) -> str:
    """
    Formats a JSON signal card into a premium, beautifully structured WhatsApp message,
    featuring dynamic conviction upping headers based on the number of active algorithms.
    """
    politician = card.get("politician_name", "Unknown Lawmaker")
    chamber = card.get("chamber", "Congress")
    committee = card.get("committee", "None")
    ticker = card.get("ticker", "--")
    direction = card.get("trade_direction", "Transaction")
    value = card.get("estimated_value", "Unknown")
    score = card.get("probability_score", 0.0)
    reason = card.get("reason", "No reason provided.")
    
    # Flag conviction metrics
    active_flags = card.get("active_flags", [])
    total_flags = card.get("total_flags", 1)
    multiplier = card.get("leverage_multiplier", 1.0)
    
    # Dynamic conviction header
    if total_flags == 3:
        header = f"🔥 *MAX CONVICTION SIGNAL (3x Leverage!)* 🔥"
    elif total_flags == 2:
        header = f"🚨 *STAKES UPPED ALERT (2x Leverage!)* 🚨"
    else:
        header = f"🚀 *CONGRESSIONAL INSIDER ALERT* 🚀"
        
    # Suggested strategy metrics
    suggested_entry = card.get("suggested_entry", "Next market open")
    suggested_size = card.get("suggested_size", "2% of portfolio")
    suggested_exit = card.get("suggested_exit", "After 90 days or 50% profit (whichever is first)")

    msg = f"{header}\n"
    msg += f"----------------------------------------\n"
    msg += f"👤 *Lawmaker*: {politician} ({chamber})\n"
    msg += f"🏛️ *Committee*: {committee}\n"
    msg += f"📈 *Stock*: {ticker}\n"
    msg += f"💼 *Action*: {direction}\n"
    msg += f"💰 *Est. Value*: {value}\n"
    msg += f"🎯 *Probability*: {score:.2%}\n"
    msg += f"⚡ *Active Triggers*: {', '.join(active_flags)}\n\n"
    msg += f"📝 *Reasoning*:\n{reason}\n\n"
    msg += f"💡 *Suggested Action Strategy*:\n"
    msg += f"• *Entry*: {suggested_entry}\n"
    msg += f"• *Position Size*: *{suggested_size}* (Multiplier: {multiplier:.1f}x)\n"
    msg += f"• *Exit Plan*: {suggested_exit}\n"
    msg += f"----------------------------------------"
    return msg
