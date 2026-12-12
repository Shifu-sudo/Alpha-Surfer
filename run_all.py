import os
import sys
import time
import yaml
import pytz
import argparse
import importlib
from datetime import datetime
from typing import List, Dict, Any

# Ensure project root is in sys.path
_PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PROJECT_ROOT not in sys.path:
    sys.path.append(_PROJECT_ROOT)

from bot.dispatcher import dispatch_signals
from bot.signal_card import SignalCard

# Load shared environment secrets
from dotenv import load_dotenv
load_dotenv(os.path.join(_PROJECT_ROOT, ".env"))

def load_strategies_config() -> List[Dict[str, Any]]:
    config_path = os.path.join(_PROJECT_ROOT, "strategies.yaml")
    if not os.path.exists(config_path):
        print(f"[!] Registry file strategies.yaml not found at root.")
        return []
    with open(config_path, 'r') as f:
        data = yaml.safe_load(f)
    return data.get("strategies", [])

def execute_strategy(strat_info: Dict[str, Any], days_ago: int = 7, dry_run: bool = False) -> Dict[str, Any]:
    name = strat_info["name"]
    module_path = strat_info["module"]
    market = strat_info["market"]
    
    print(f"\n" + "="*60)
    print(f"[*] RUNNING STRATEGY PIPELINE: {name} ({market})")
    print(f"[*] Module: {module_path}")
    print("="*60 + "\n")
    
    try:
        # Dynamically import strategy module and initialize Strategy adapter class
        mod = importlib.import_module(module_path)
        strategy = mod.Strategy()
        
        # Run strategy
        signals = strategy.run(days_ago=days_ago, dry_run=dry_run)
        
        # Recover additional outputs if strategy tracks them
        exit_alerts = getattr(strategy, "exit_alerts", [])
        total_filings = getattr(strategy, "total_filings", 0)
        total_trades = getattr(strategy, "total_trades", 0)
        
        print(f"[+] Strategy {name} execution finished successfully.")
        print(f"    - New signals generated: {len(signals)}")
        print(f"    - Exit alerts generated: {len(exit_alerts)}")
        
        return {
            "success": True,
            "signals": signals,
            "exit_alerts": exit_alerts,
            "total_filings": total_filings,
            "total_trades": total_trades
        }
    except Exception as e:
        print(f"[!] Error executing strategy {name}: {e}")
        import traceback
        traceback.print_exc()
        return {
            "success": False,
            "signals": [],
            "exit_alerts": [],
            "total_filings": 0,
            "total_trades": 0
        }

def run_once(target_strategy_name: str = None, days_ago: int = 7, dry_run: bool = False):
    """
    Executes all enabled strategies (or a single requested strategy) once and dispatches results.
    """
    strategies = load_strategies_config()
    
    active_signals: List[SignalCard] = []
    active_exit_alerts: List[str] = []
    global_filings = 0
    global_trades = 0
    
    ran_any = False
    
    for strat in strategies:
        # Filter if a specific strategy is targetted
        if target_strategy_name and strat["name"] != target_strategy_name:
            continue
            
        if not target_strategy_name and not strat.get("enabled", True):
            print(f"[-] Strategy {strat['name']} is disabled in strategies.yaml. Skipping.")
            continue
            
        ran_any = True
        res = execute_strategy(strat, days_ago=days_ago, dry_run=dry_run)
        if res["success"]:
            active_signals.extend(res["signals"])
            active_exit_alerts.extend(res["exit_alerts"])
            global_filings += res["total_filings"]
            global_trades += res["total_trades"]
            
    if not ran_any:
        if target_strategy_name:
            print(f"[!] Target strategy '{target_strategy_name}' was not found or run.")
        else:
            print("[!] No enabled strategies to run.")
        return

    # Read global secrets from shared top-level config or environment
    phone = os.getenv("WHATSAPP_PHONE", "")
    apikey = os.getenv("WHATSAPP_API_KEY", "")
    threshold = float(os.getenv("ALERT_THRESHOLD", "0.80"))
    
    # Unified Dispatch
    print("\n[*] Dispatching aggregated signals via Unified Dispatcher...")
    dispatch_signals(
        signals=active_signals,
        exit_alerts=active_exit_alerts,
        dry_run=dry_run,
        total_filings=global_filings,
        total_trades=global_trades,
        phone=phone,
        apikey=apikey,
        alert_threshold=threshold
    )

def run_scheduler_daemon(dry_run: bool = False):
    print("==================================================")
    print("[*] STARTING GLOBAL MULTI-MARKET INSIDER SCHEDULER")
    print("==================================================")
    
    strategies = load_strategies_config()
    enabled_strats = [s for s in strategies if s.get("enabled", True)]
    
    print(f"[*] Loaded {len(enabled_strats)} active strategies:")
    for strat in enabled_strats:
        print(f"    - {strat['name']} ({strat['market']}) scheduled at {strat['schedule']} in {strat['timezone']}")
        
    last_run_dates: Dict[str, str] = {} # strat_name -> last_run_date_string (YYYY-MM-DD)

    while True:
        try:
            strategies = load_strategies_config()
            enabled_strats = [s for s in strategies if s.get("enabled", True)]
            
            for strat in enabled_strats:
                name = strat["name"]
                sched_time_str = strat["schedule"] # e.g. "07:00"
                tz_name = strat["timezone"] # e.g. "US/Eastern"
                
                # Get current time in strategy's target timezone
                target_tz = pytz.timezone(tz_name)
                now_in_tz = datetime.now(target_tz)
                today_str = now_in_tz.strftime('%Y-%m-%d')
                
                # Parse schedule hour and minute
                sh, sm = map(int, sched_time_str.split(':'))
                
                # Trigger strategy execution if local time matches scheduled hour/minute and not already run today
                if now_in_tz.hour == sh and now_in_tz.minute == sm:
                    if last_run_dates.get(name) != today_str:
                        print(f"\n[+] Clock matched schedule for strategy '{name}' ({sched_time_str} {tz_name})")
                        run_once(target_strategy_name=name, days_ago=7, dry_run=dry_run)
                        last_run_dates[name] = today_str
                        
            # Sleep for 30 seconds before checking again
            time.sleep(30)
            
        except KeyboardInterrupt:
            print("\n[*] Scheduler daemon stopped by user. Exiting gracefully.")
            break
        except Exception as e:
            print(f"[!] Error in global scheduler daemon loop: {e}")
            time.sleep(60)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Global Multi-Market Insider Strategy Orchestrator & Scheduler")
    parser.add_argument("--run-now", action="store_true", help="Trigger strategies immediately and exit")
    parser.add_argument("--strategy", type=str, default=None, help="Execute only a specific strategy by name")
    parser.add_argument("--days", type=int, default=7, help="Days of filing disclosures to pull (default: 7)")
    parser.add_argument("--dry-run", action="store_true", help="Perform a dry run without sending actual WhatsApp API requests")
    
    args = parser.parse_args()
    
    if args.run_now or args.strategy:
        print(f"[*] Starting one-off orchestrator execution...")
        run_once(
            target_strategy_name=args.strategy,
            days_ago=args.days,
            dry_run=args.dry_run
        )
    else:
        run_scheduler_daemon(dry_run=args.dry_run)
