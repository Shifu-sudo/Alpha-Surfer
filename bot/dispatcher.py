import os
import sys
from datetime import datetime
from typing import List, Optional
from bot.signal_card import SignalCard
from bot.whatsapp_bot import send_whatsapp_alert, format_whatsapp_signal

# A mapping of country code to country flag/symbol for beautiful alert decoration
MARKET_EMOJIS = {
    "US": "🇺🇸",
    "BR": "🇧🇷",
    "UK": "🇬🇧",
    "EU": "🇪🇺",
    "RU": "🇷🇺",
    "IN": "🇮🇳",
    "CN": "🇨🇳",
    "ZA": "🇿🇦",
}

def safe_print(text_str: str):
    """
    Prints to standard output, falling back to ASCII character replacement if encoding fails.
    """
    try:
        print(text_str)
    except UnicodeEncodeError:
        try:
            print(text_str.encode(sys.stdout.encoding or 'utf-8', errors='replace').decode(sys.stdout.encoding or 'utf-8'))
        except Exception:
            print(text_str.encode('ascii', errors='replace').decode('ascii'))

def format_card_for_whatsapp(card: SignalCard) -> str:
    """
    Formats a generic SignalCard into a premium, beautifully structured WhatsApp message.
    """
    flag = MARKET_EMOJIS.get(card.market.upper(), "🌐")
    
    # Dynamic conviction header
    if card.conviction == 3:
        header = f"🔥 *MAX CONVICTION {flag} {card.market} SIGNAL ({card.leverage_multiplier:.1f}x Leverage!)* 🔥"
    elif card.conviction == 2:
        header = f"🚨 *STAKES UPPED {flag} {card.market} ALERT ({card.leverage_multiplier:.1f}x Leverage!)* 🚨"
    else:
        header = f"🚀 *{flag} {card.market} INSIDER ALERT* 🚀"
        
    msg = f"{header}\n"
    msg += f"----------------------------------------\n"
    msg += f"👤 *Insider / Lawmaker*: {card.politician_name} ({card.market})\n"
    msg += f"📈 *Instrument / Stock*: {card.ticker}\n"
    msg += f"💼 *Action*: {card.direction.upper()}\n"
    msg += f"🎯 *Probability Score*: {card.probability:.2%}\n"
    if card.active_flags:
        msg += f"⚡ *Active Triggers*: {', '.join(card.active_flags)}\n"
    msg += f"\n📝 *Reasoning*:\n{card.reason}\n\n"
    msg += f"💡 *Suggested Action Strategy*:\n"
    msg += f"• *Entry*: {card.suggested_entry}\n"
    msg += f"• *Position Size*: *{card.suggested_size}* (Multiplier: {card.leverage_multiplier:.1f}x)\n"
    msg += f"• *Exit Plan*: {card.suggested_exit}\n"
    msg += f"----------------------------------------"
    return msg

def dispatch_signals(
    signals: List[SignalCard],
    exit_alerts: List[str] = None,
    dry_run: bool = False,
    total_filings: int = 0,
    total_trades: int = 0,
    phone: str = "",
    apikey: str = "",
    alert_threshold: float = 0.80
):
    """
    Sends all alerts (entries, exits, or daily status) out via the unified bot channel.
    """
    if exit_alerts is None:
        exit_alerts = []
        
    all_whatsapp_messages = []
    
    # Add exit alerts first (if any)
    all_whatsapp_messages.extend(exit_alerts)
    
    # Add formatted entry signals
    for sig in signals:
        formatted = format_card_for_whatsapp(sig)
        all_whatsapp_messages.append(formatted)
        
    if all_whatsapp_messages:
        dispatched_count = 0
        for msg in all_whatsapp_messages:
            if dry_run:
                safe_print("\n--- [DRY-RUN UNIFIED WHATSAPP ALERT] ---")
                safe_print(msg)
                safe_print("----------------------------------------\n")
                dispatched_count += 1
            else:
                success = send_whatsapp_alert(
                    phone=phone,
                    apikey=apikey,
                    message=msg
                )
                if success:
                    dispatched_count += 1
        safe_print(f"[+] Unified Dispatcher: Dispatched {dispatched_count}/{len(all_whatsapp_messages)} alerts successfully.")
    else:
        # Fallback daily status report if no signals were generated today
        msg = (
            f"📊 *GLOBAL DAILY PIPELINE REPORT*\n"
            f"----------------------------------------\n"
            f"✅ *Global Status*: Healthy\n"
            f"📅 *Date*: {datetime.now().strftime('%Y-%m-%d')}\n"
            f"🔍 *Total Filings Scraped*: {total_filings}\n"
            f"📈 *New Trades Processed*: {total_trades}\n"
            f"🎯 *High-Confidence Alerts*: {len(signals)}\n"
            f"----------------------------------------\n"
            f"No trade ideas met the {alert_threshold:.0%} confidence threshold globally today."
        )
        if dry_run:
            safe_print("\n--- [DRY-RUN GLOBAL STATUS REPORT] ---")
            safe_print(msg)
            safe_print("---------------------------------------\n")
        else:
            send_whatsapp_alert(
                phone=phone,
                apikey=apikey,
                message=msg
            )
        safe_print("[+] Unified Dispatcher: Dispatched quiet daily global status report.")
