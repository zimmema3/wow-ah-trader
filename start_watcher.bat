@echo off
rem AH Trader - sleduje Auctionator.lua a po kazdem /reload posle data na GitHub
cd /d "%~dp0"
python -m ahtrader watch
pause
