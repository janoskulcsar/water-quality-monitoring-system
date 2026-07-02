#include <Wire.h>
#include <LiquidCrystal_I2C.h>

LiquidCrystal_I2C lcd(0x27, 16, 2);

const int PIN_PH = A0;
const int PIN_TURB = A1;
const int PIN_COND = A2;

const int SDA_PIN = A4;
const int SCL_PIN = A5;

// A pH-szenzor három pufferoldattal lett beállítva.
// Az ADC-értékek a saját mérésekből származnak, ezért a konkrét prototípushoz tartoznak.
const float PH_LOW = 4.01;
const int RAW_LOW = 762;

const float PH_MID = 7.00;
const int RAW_MID = 714;

const float PH_HIGH = 10.01;
const int RAW_HIGH = 645;

// A zavarosság mérése ennél a prototípusnál relatív skálán történik.
// A tiszta csapvíznél mért nyers értékhez képest számolja a program az eltérést.
const int TURB_CLEAR_RAW = 798;
const float TURB_NTU_PER_RAW = 0.5;

// A vezetőképesség-szenzorhoz használt becsült felső mérési tartomány.
// A kapott érték tájékoztató jellegű, nem laboratóriumi pontosságú EC-mérés.
const float EC_MAX = 2000.0;

// A kijelzőn megjelenő szűrt értékek.
// Ezeket nem minden ciklusban cseréli le azonnal a program, hanem fokozatosan közelíti az új méréshez.
float phFiltered = 7.0;
float turbFiltered = 0.0;
float condFiltered = 0.0;

bool firstRead = true;

// Időzítéshez használt változók. A millis() miatt a program nem áll meg hosszú delay-ekkel.
unsigned long lastLCDUpdate = 0;
unsigned long lastSerialUpdate = 0;
unsigned long lastLCDCheck = 0;

// Akkor nő, ha egymás után több mérés is határértéken kívül van.
// Így a kijelző nem váltogat azonnal POTABLE és CHECK között egyetlen zajos mérés miatt.
int badCounter = 0;

void recoverI2C() {
  pinMode(SDA_PIN, INPUT_PULLUP);
  pinMode(SCL_PIN, INPUT_PULLUP);
  delay(10);

  // Ha az SDA vonal beragad alacsony szinten, néhány SCL impulzus felszabadíthatja a buszt.
  if (digitalRead(SDA_PIN) == LOW) {
    pinMode(SCL_PIN, OUTPUT);

    for (int i = 0; i < 9; i++) {
      digitalWrite(SCL_PIN, LOW);
      delayMicroseconds(10);
      digitalWrite(SCL_PIN, HIGH);
      delayMicroseconds(10);
    }

    pinMode(SCL_PIN, INPUT_PULLUP);
  }

  // Kézi STOP feltétel az I2C busz visszaállításához.
  pinMode(SDA_PIN, OUTPUT);
  digitalWrite(SDA_PIN, LOW);
  delayMicroseconds(10);

  pinMode(SCL_PIN, OUTPUT);
  digitalWrite(SCL_PIN, HIGH);
  delayMicroseconds(10);

  pinMode(SDA_PIN, INPUT_PULLUP);
  delayMicroseconds(10);

  Wire.begin();
  delay(50);

  lcd.init();
  lcd.backlight();
  lcd.clear();
}

bool checkLCD() {
  Wire.beginTransmission(0x27);
  byte error = Wire.endTransmission();

  return error == 0;
}

// Egyetlen analogRead() érték könnyen zajos lehet, ezért több mintából számol átlagot.
// A 20 mérés elég stabil eredményt ad, de még nem lassítja le zavaróan a kijelzést.
int readAverageStable(int pin) {
  long sum = 0;

  for (int i = 0; i < 20; i++) {
    sum += analogRead(pin);
    delay(3);
  }

  return sum / 20;
}

// A pH számítása két lineáris szakaszból áll.
// 4.01 és 7.00 között az első, 7.00 és 10.01 között a második kalibrációs egyenes érvényes.
float calculatePH(int rawPH) {
  float ph;

  if (rawPH >= RAW_MID) {
    // Szakasz a pH 4.01 és pH 7.00 pufferpontok között.
    ph = PH_LOW + (float)(rawPH - RAW_LOW) * (PH_MID - PH_LOW) / (float)(RAW_MID - RAW_LOW);
  } else {
    // Szakasz a pH 7.00 és pH 10.01 pufferpontok között.
    ph = PH_MID + (float)(rawPH - RAW_MID) * (PH_HIGH - PH_MID) / (float)(RAW_HIGH - RAW_MID);
  }

  return ph;
}

void setup() {
  Serial.begin(9600);

  Wire.begin();

  lcd.init();
  lcd.backlight();

  lcd.setCursor(0, 0);
  lcd.print("System active");
  lcd.setCursor(0, 1);
  lcd.print("Live measuring");

  delay(1000);
  lcd.clear();
}

void loop() {
  // Az LCD I2C kapcsolatát időnként ellenőrzi a program.
  // A prototípusban hosszabb vezetékek vannak, ezért ritkán előfordulhat kapcsolatvesztés.
  if (millis() - lastLCDCheck >= 5000) {
    lastLCDCheck = millis();

    if (!checkLCD()) {
      Serial.println("LCD lost - recovering...");
      recoverI2C();
      Serial.println("Recovery done");
    }
  }

  // Nyers ADC-értékek beolvasása a három analóg bemenetről.
  int rawPH = readAverageStable(PIN_PH);
  int rawTurb = readAverageStable(PIN_TURB);
  int rawCond = readAverageStable(PIN_COND);

  // A pH érték a hárompontos kalibráció alapján készül el.
  float ph = calculatePH(rawPH);

  // Relatív zavarosság: a tiszta víznél felvett alapértékhez képest számol eltérést.
  float turb = (TURB_CLEAR_RAW - rawTurb) * TURB_NTU_PER_RAW;

  if (turb < 0) {
    turb = 0;
  }

  // A vezetőképesség becslése az ADC 0-1023 tartományából.
  float cond = rawCond * (EC_MAX / 1023.0);

  if (firstRead) {
    // Az első mérésnél nincs előző érték, ezért a szűrt változók közvetlenül megkapják az aktuális adatokat.
    phFiltered = ph;
    turbFiltered = turb;
    condFiltered = cond;
    firstRead = false;
  } else {
    // A pH gyorsabban követi a változást, mert kalibrálás közben fontos volt a jól látható reakció.
    // Ha a kijelzés túl érzékenynek tűnik, az alphaPH értéke csökkenthető.
    float alphaPH = 0.80;

    // A zavarosság és az EC lassabban frissül, hogy a kijelzőn ne ugráljanak a számok.
    float alphaOther = 0.25;

    phFiltered = phFiltered + alphaPH * (ph - phFiltered);
    turbFiltered = turbFiltered + alphaOther * (turb - turbFiltered);
    condFiltered = condFiltered + alphaOther * (cond - condFiltered);
  }

  // Egyszerű, prototípus-szintű határértékek.
  // A POTABLE felirat csak tájékoztató jelzés, nem helyettesít hivatalos ivóvíz- vagy mikrobiológiai vizsgálatot.
  bool phOK = phFiltered >= 6.5 && phFiltered <= 8.5;
  bool turbOK = turbFiltered < 5;
  bool condOK = condFiltered < 500;

  bool currentOK = phOK && turbOK && condOK;

  // A hibaszámláló megakadályozza, hogy egyetlen kiugró adat miatt azonnal CHECK jelenjen meg.
  if (currentOK) {
    badCounter = 0;
  } else {
    badCounter++;
  }

  bool ok = badCounter < 3;

  // Az LCD fél másodpercenként frissül, így a kijelzés élőnek hat, de még jól olvasható marad.
  if (millis() - lastLCDUpdate >= 500) {
    lastLCDUpdate = millis();

    lcd.setCursor(0, 0);
    lcd.print("pH:");
    lcd.print(phFiltered, 1);
    lcd.print(" T:");
    lcd.print(turbFiltered, 1);
    lcd.print("   ");

    lcd.setCursor(0, 1);
    lcd.print("EC:");
    lcd.print(condFiltered, 0);

    if (ok) {
      lcd.print(" POTABLE ");
    } else {
      lcd.print(" CHECK!  ");
    }

    lcd.print("   ");
  }

  // A soros monitorra másodpercenként kerül ki egy diagnosztikai sor.
  // Előre a számított értékek kerülnek, hogy a Python naplózó ezeket olvassa be, ne a nyers ADC-adatokat.
  if (millis() - lastSerialUpdate >= 1000) {
    lastSerialUpdate = millis();

    Serial.print("pH=");
    Serial.print(phFiltered, 2);
    Serial.print(" | Turb=");
    Serial.print(turbFiltered, 1);
    Serial.print(" NTU | EC=");
    Serial.print(condFiltered, 0);
    Serial.print(" uS/cm | Raw[pH=");
    Serial.print(rawPH);
    Serial.print(", Turb=");
    Serial.print(rawTurb);
    Serial.print(", EC=");
    Serial.print(rawCond);
    Serial.print("] | Status: ");
    Serial.println(ok ? "POTABLE" : "CHECK");
  }
}
