"""
Main Window for BGA TM Scraper GUI Application
"""

import tkinter as tk
from tkinter import ttk, messagebox
import sys
import os
from pathlib import Path

from gui.components.config_manager import ConfigManager
from gui.tabs.analysis_tab import AnalysisTab
from gui.tabs.settings_tab import SettingsTab
from gui.tabs.scraping_tab import ScrapingTab
from gui.tabs.statistics_tab import StatisticsTab
from gui.tabs.download_tab import DownloadTab
from gui.tabs.scheduler_tab import SchedulerTab


class MainWindow:
    """Main application window with tabbed interface"""
    
    def __init__(self, root):
        self.root = root
        self.config_manager = ConfigManager()
        
        self.setup_window()
        self.create_menu()
        self.create_update_banner()
        self.create_tabs()
        self.create_status_bar()
        
        # Load saved window state
        self.load_window_state()
        
        # Handle window closing
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

        self.start_update_check()
    
    def get_resource_path(self, relative_path):
        """Get absolute path to resource, works for dev and for PyInstaller"""
        try:
            # PyInstaller creates a temp folder and stores path in _MEIPASS
            base_path = sys._MEIPASS
        except Exception:
            # If not running as PyInstaller bundle, use the script directory
            base_path = os.path.abspath(".")
        
        return os.path.join(base_path, relative_path)
    
    def setup_window(self):
        """Configure the main window"""
        self.root.title("BGA TM Scraper")
        self.root.geometry("900x700")
        self.root.minsize(800, 600)
        
        # Configure the main grid
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)  # row 0 is the update banner
        
        # Set window and taskbar icon to our custom Mars icon
        self._set_window_icon()
    
    def _set_window_icon(self):
        """Set both window and taskbar icons"""
        icon_paths_to_try = []
        
        # Try bundled resource path first (for PyInstaller)
        try:
            bundled_path = self.get_resource_path("assets/mars_icon.ico")
            if os.path.exists(bundled_path):
                icon_paths_to_try.append(bundled_path)
        except:
            pass
        
        # Try relative path (for development)
        if os.path.exists("assets/mars_icon.ico"):
            icon_paths_to_try.append("assets/mars_icon.ico")
        
        # Try to set the icon using available paths
        icon_set = False
        for icon_path in icon_paths_to_try:
            try:
                # Set both window icon and taskbar icon
                self.root.iconbitmap(icon_path)
                # Also try wm_iconbitmap for better Windows compatibility
                self.root.wm_iconbitmap(icon_path)
                print(f"Successfully set icon using: {icon_path}")
                icon_set = True
                break
            except Exception as e:
                print(f"Failed to set icon with {icon_path}: {e}")
                continue
        
        if not icon_set:
            print("Could not set custom icon, using default")
            try:
                # Try default system icon as final fallback
                self.root.iconbitmap(default="")
            except:
                pass
        
        # Force icon update after window is shown
        self.root.after(100, self._force_icon_update)
    
    def _force_icon_update(self):
        """Force update the taskbar icon after window is fully initialized"""
        try:
            # Try to refresh the icon after the window is shown
            icon_paths_to_try = []
            
            # Try bundled resource path first
            try:
                bundled_path = self.get_resource_path("assets/mars_icon.ico")
                if os.path.exists(bundled_path):
                    icon_paths_to_try.append(bundled_path)
            except:
                pass
            
            # Try relative path
            if os.path.exists("assets/mars_icon.ico"):
                icon_paths_to_try.append("assets/mars_icon.ico")
            
            for icon_path in icon_paths_to_try:
                try:
                    # Force update both window and taskbar icon
                    self.root.iconbitmap(icon_path)
                    self.root.wm_iconbitmap(icon_path)
                    # Update window to force taskbar refresh
                    self.root.update_idletasks()
                    break
                except:
                    continue
        except:
            pass
    
    def create_menu(self):
        """Create the application menu bar"""
        menubar = tk.Menu(self.root)
        self.root.config(menu=menubar)
        
        # File menu
        file_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="File", menu=file_menu)
        file_menu.add_command(label="Import Config...", command=self.import_config)
        file_menu.add_command(label="Export Config...", command=self.export_config)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.on_closing)
        
        # Help menu
        help_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Help", menu=help_menu)
        help_menu.add_command(label="Open debug folder", command=self.open_debug_folder)
        help_menu.add_command(label="About", command=self.show_about)
    
    UPDATE_CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000

    def create_update_banner(self):
        """Create the banner shown above the tabs while a newer release exists (hidden until then)"""
        self.update_info = None
        self._update_result = None
        background = "#fff3cd"
        self.update_banner = tk.Frame(self.root, background=background, highlightbackground="#e0c36a",
                                      highlightthickness=1)
        self.update_banner_label = tk.Label(self.update_banner, background=background, foreground="#5c4400",
                                            anchor=tk.W, font=("TkDefaultFont", 9, "bold"))
        self.update_banner_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 5), pady=6)
        ttk.Button(self.update_banner, text="Download", command=self.open_update_download).pack(
            side=tk.RIGHT, padx=(5, 10), pady=4)

    def start_update_check(self):
        """Ask GitHub for a newer release in the background, now and every few hours"""
        import threading
        try:
            from gui.version import BUILD_VERSION
        except ImportError:
            return  # a source checkout without a version stamp has nothing to compare

        def worker():
            from gui.update_check import check_for_update
            self._update_result = check_for_update(BUILD_VERSION)

        def collect(thread):
            # Tk is only touched from the main thread: poll for the worker's result.
            if thread.is_alive():
                self.root.after(500, collect, thread)
                return
            if self._update_result:
                self.show_update_banner(self._update_result, BUILD_VERSION)
            self.root.after(self.UPDATE_CHECK_INTERVAL_MS, self.start_update_check)

        thread = threading.Thread(target=worker, name="update-check", daemon=True)
        thread.start()
        self.root.after(500, collect, thread)

    def show_update_banner(self, update_info, current_version):
        """Show the banner for a newer release; it stays until the client is replaced"""
        self.update_info = update_info
        self.update_banner_label.config(
            text=f"A new version of the scraper is available: {update_info['version']} "
                 f"(you are running {current_version}).")
        self.update_banner.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 0))

    def open_update_download(self):
        """Open the release page of the newer version in the browser"""
        import webbrowser
        if self.update_info:
            webbrowser.open(self.update_info["url"])

    def create_tabs(self):
        """Create the main tabbed interface"""
        # Create notebook widget for tabs
        self.notebook = ttk.Notebook(self.root)
        self.notebook.grid(row=1, column=0, sticky="nsew", padx=10, pady=10)
        
        # Create tab instances
        self.settings_tab = SettingsTab(self.notebook, self.config_manager)
        self.scraping_tab = ScrapingTab(self.notebook, self.config_manager)
        self.statistics_tab = StatisticsTab(self.notebook, self.config_manager)
        self.download_tab = DownloadTab(self.notebook, self.config_manager)
        self.analysis_tab = AnalysisTab(self.notebook, self.config_manager)
        self.scheduler_tab = SchedulerTab(self.notebook, self.config_manager)

        # Add tabs to notebook
        self.notebook.add(self.settings_tab.frame, text="⚙️ Settings")
        self.notebook.add(self.scraping_tab.frame, text="🚀 Scraping")
        self.notebook.add(self.scheduler_tab.frame, text="📅 Scheduler")
        self.notebook.add(self.download_tab.frame, text="💾 Download Data")
        self.notebook.add(self.statistics_tab.frame, text="📊 Statistics")
        self.notebook.add(self.analysis_tab.frame, text="📈 Analysis")
        
        # Bind tab change event
        self.notebook.bind("<<NotebookTabChanged>>", self.on_tab_changed)
    
    def create_status_bar(self):
        """Create the status bar at the bottom"""
        self.status_frame = ttk.Frame(self.root)
        self.status_frame.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 10))
        
        # Status label
        self.status_label = ttk.Label(
            self.status_frame, 
            text="Ready", 
            relief=tk.SUNKEN, 
            anchor=tk.W
        )
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        
        # Version label
        try:
            from gui.version import BUILD_VERSION
            version_string = BUILD_VERSION
        except ImportError:
            # Fallback for development (when version.py doesn't exist)
            from datetime import datetime, timezone
            version_string = datetime.now(timezone.utc).strftime("v%Y.%m.%d.%H%M-dev")
        
        self.version_label = ttk.Label(
            self.status_frame,
            text=version_string,
            relief=tk.SUNKEN,
            anchor=tk.E,
            font=("TkDefaultFont", 8),
            foreground="gray"
        )
        self.version_label.pack(side=tk.RIGHT, padx=(5, 0))
    
    def load_window_state(self):
        """Load saved window state from config"""
        ui_settings = self.config_manager.get_section("ui_settings")
        
        # Restore window size
        if "window_size" in ui_settings:
            width, height = ui_settings["window_size"]
            self.root.geometry(f"{width}x{height}")
        
        # Restore last selected tab
        if "last_tab" in ui_settings:
            try:
                self.notebook.select(ui_settings["last_tab"])
            except:
                pass  # Invalid tab index, ignore
    
    def save_window_state(self):
        """Save current window state to config"""
        # Get current window size
        geometry = self.root.geometry()
        width, height = geometry.split("+")[0].split("x")
        
        # Get current tab
        current_tab = self.notebook.index(self.notebook.select())
        
        # Update config
        ui_settings = {
            "window_size": [int(width), int(height)],
            "last_tab": current_tab
        }
        self.config_manager.update_section("ui_settings", ui_settings)
        self.config_manager.save_config()
    
    def on_tab_changed(self, event):
        """Handle tab change events"""
        selected_tab = self.notebook.select()
        tab_text = self.notebook.tab(selected_tab, "text")
        
        # Update status
        self.update_status(f"Switched to {tab_text}")
        
        # Refresh tab content if needed
        current_index = self.notebook.index(selected_tab)
        if current_index == 3:  # Statistics tab
            self.statistics_tab.refresh_data()
    
    def update_status(self, message):
        """Update the status bar message"""
        self.status_label.config(text=message)
        self.root.update_idletasks()
    
    def import_config(self):
        """Import configuration from JSON file"""
        from tkinter import filedialog
        
        file_path = filedialog.askopenfilename(
            title="Import Configuration",
            filetypes=[("JSON files", "*.json"), ("Python files", "*.py"), ("All files", "*.*")]
        )
        
        if file_path:
            try:
                if file_path.endswith('.json'):
                    # Import from JSON file
                    self.config_manager.import_config(file_path)
                    messagebox.showinfo("Import Success", f"Configuration imported from:\n{file_path}")
                    
                    # Reload settings in the settings tab
                    self.settings_tab.load_settings()
                    
                elif file_path.endswith('.py'):
                    # Import from Python config file (like config.py)
                    self._import_from_python_config(file_path)
                    
                else:
                    messagebox.showwarning("Import Warning", "Please select a JSON or Python config file.")
                    
            except Exception as e:
                messagebox.showerror("Import Error", f"Failed to import config:\n{str(e)}")
    
    def _import_from_python_config(self, file_path):
        """Import configuration from Python config file (like config.py)"""
        import importlib.util
        
        try:
            # Load the Python module
            spec = importlib.util.spec_from_file_location("config", file_path)
            config_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(config_module)
            
            # Extract relevant settings
            imported_settings = {}
            
            # BGA credentials
            if hasattr(config_module, 'BGA_EMAIL') and hasattr(config_module, 'BGA_PASSWORD'):
                imported_settings['bga_credentials'] = {
                    'email': config_module.BGA_EMAIL,
                    'password': config_module.BGA_PASSWORD
                }
            
            # Browser settings
            browser_settings = {}
            if hasattr(config_module, 'CHROME_PATH'):
                browser_settings['chrome_path'] = config_module.CHROME_PATH
            if hasattr(config_module, 'CHROMEDRIVER_PATH'):
                browser_settings['chromedriver_path'] = config_module.CHROMEDRIVER_PATH
            if hasattr(config_module, 'HEADLESS'):
                browser_settings['headless'] = config_module.HEADLESS
            if browser_settings:
                imported_settings['browser_settings'] = browser_settings
            
            # API settings
            api_settings = {}
            if hasattr(config_module, 'API_KEY'):
                api_settings['api_key'] = config_module.API_KEY
            if hasattr(config_module, 'API_BASE_URL'):
                api_settings['base_url'] = config_module.API_BASE_URL
            if api_settings:
                imported_settings['api_settings'] = api_settings
            
            # Scraping settings
            scraping_settings = {}
            if hasattr(config_module, 'REQUEST_DELAY'):
                scraping_settings['request_delay'] = config_module.REQUEST_DELAY
            if hasattr(config_module, 'MAX_RETRIES'):
                scraping_settings['max_retries'] = config_module.MAX_RETRIES
            if scraping_settings:
                imported_settings['scraping_settings'] = scraping_settings
            
            # Email settings
            email_settings = {}
            if hasattr(config_module, 'EMAIL_ENABLED'):
                email_settings['enabled'] = config_module.EMAIL_ENABLED
            if hasattr(config_module, 'SENDER_EMAIL'):
                email_settings['sender_email'] = config_module.SENDER_EMAIL
            if hasattr(config_module, 'APP_PASSWORD'):
                email_settings['app_password'] = config_module.APP_PASSWORD
            if hasattr(config_module, 'RECIPIENT_EMAIL'):
                email_settings['recipient_email'] = config_module.RECIPIENT_EMAIL
            if email_settings:
                imported_settings['email_settings'] = email_settings
            
            # Update config manager with imported settings
            for section, settings in imported_settings.items():
                if section == 'bga_credentials':
                    self.config_manager.set_bga_credentials(settings['email'], settings['password'])
                else:
                    self.config_manager.update_section(section, settings)
            
            # Save the updated config
            self.config_manager.save_config()
            
            # Reload settings in the settings tab
            self.settings_tab.load_settings()
            
            messagebox.showinfo("Import Success", 
                               f"Configuration imported from Python file:\n{file_path}\n\n"
                               f"Imported {len(imported_settings)} sections.")
            
        except Exception as e:
            messagebox.showerror("Import Error", 
                               f"Failed to import from Python config:\n{str(e)}\n\n"
                               "Make sure the file is a valid Python config file.")
    
    def export_config(self):
        """Export current configuration"""
        from tkinter import filedialog
        
        file_path = filedialog.asksaveasfilename(
            title="Export configuration",
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")]
        )
        
        if file_path:
            try:
                self.config_manager.export_config(file_path)
                messagebox.showinfo("Export Success", f"Configuration exported to:\n{file_path}")
            except Exception as e:
                messagebox.showerror("Export Error", f"Failed to export config:\n{str(e)}")
    
    def open_debug_folder(self):
        """Open the folder with client.log, failures.jsonl and the pages of failed games"""
        try:
            from bga_tm_scraper.diagnostics import debug_dir
            os.startfile(debug_dir())
        except Exception as e:
            messagebox.showerror("Debug folder", f"Could not open the debug folder:\n{str(e)}")

    def show_about(self):
        """Show about dialog"""
        about_text = """Terraforming Mars gamelog scraper for Board Game Arena

Made by StrandedKnight with contributions and help from the community in the hodgepodge Discord"""
        
        messagebox.showinfo("About BGA TM Scraper", about_text)
    
    def on_closing(self):
        """Handle application closing"""
        # Save window state
        self.save_window_state()
        
        # Check if any operations are running
        if hasattr(self.scraping_tab, 'is_scraping') and self.scraping_tab.is_scraping:
            if messagebox.askokcancel("Quit", "Scraping is in progress. Do you want to quit?"):
                self.scraping_tab.stop_scraping()
                self.root.destroy()
        else:
            self.root.destroy()
