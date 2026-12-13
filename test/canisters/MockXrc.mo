/// A stand-in for the IC exchange rate canister (uf6dk), for test/py/pool_open_fee.py: get_exchange_rate with the real
/// interface (the whole ExchangeRate record and every error case), a rate per base symbol set by the test, 9 decimals,
/// and a count of the calls and of the cycles each carried. It takes 260,000,000 of them, as the real canister does for
/// a crypto/fiat rate, and refuses a call that carries fewer than 1,000,000,000.
import Map "mo:core/Map";
import Text "mo:core/Text";
import Cycles "mo:core/Cycles";

persistent actor MockXrc {
  type AssetClass = { #Cryptocurrency; #FiatCurrency };
  type Asset = { symbol : Text; class_ : AssetClass };
  type Metadata = {
    decimals : Nat32;
    base_asset_num_received_rates : Nat64;
    base_asset_num_queried_sources : Nat64;
    quote_asset_num_received_rates : Nat64;
    quote_asset_num_queried_sources : Nat64;
    standard_deviation : Nat64;
    forex_timestamp : ?Nat64;
  };
  type ExchangeRate = { base_asset : Asset; quote_asset : Asset; timestamp : Nat64; rate : Nat64; metadata : Metadata };
  type ExchangeRateError = {
    #AnonymousPrincipalNotAllowed;
    #Pending;
    #CryptoBaseAssetNotFound;
    #CryptoQuoteAssetNotFound;
    #StablecoinRateNotFound;
    #StablecoinRateTooFewRates;
    #StablecoinRateZeroRate;
    #ForexInvalidTimestamp;
    #ForexBaseAssetNotFound;
    #ForexQuoteAssetNotFound;
    #ForexAssetsNotFound;
    #RateLimited;
    #NotEnoughCycles;
    #FailedToAcceptCycles;
    #InconsistentRatesReceived;
    #Other : { code : Nat32; description : Text };
  };

  let rates = Map.empty<Text, Nat64>();
  var failing = false;
  var calls = 0;
  var lastCycles = 0;

  public func setRate(symbol : Text, rate : Nat64) : async () { Map.add(rates, Text.compare, symbol, rate) };
  public func setFailing(f : Bool) : async () { failing := f };
  public query func stats() : async { calls : Nat; lastCycles : Nat } { { calls; lastCycles } };

  public func get_exchange_rate(req : { base_asset : Asset; quote_asset : Asset; timestamp : ?Nat64 }) : async {
    #Ok : ExchangeRate;
    #Err : ExchangeRateError;
  } {
    calls += 1;
    lastCycles := Cycles.available();
    if (lastCycles < 1_000_000_000) return #Err(#NotEnoughCycles);
    ignore Cycles.accept<system>(260_000_000);
    if (failing) return #Err(#Pending);
    if (req.quote_asset.symbol != "USD") return #Err(#CryptoQuoteAssetNotFound);
    switch (Map.get(rates, Text.compare, req.base_asset.symbol)) {
      case (?r) #Ok({
        base_asset = req.base_asset;
        quote_asset = req.quote_asset;
        timestamp = 0;
        rate = r;
        metadata = {
          decimals = 9;
          base_asset_num_received_rates = 5;
          base_asset_num_queried_sources = 7;
          quote_asset_num_received_rates = 1;
          quote_asset_num_queried_sources = 1;
          standard_deviation = 0;
          forex_timestamp = null;
        };
      });
      case null #Err(#CryptoBaseAssetNotFound);
    };
  };
};
