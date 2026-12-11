"""Experimento de sensibilidad: ¿cuánto aportaría una fuente externa de clima?

Compara el XGBoost oficial (mismos predictores e hiperparámetros que
src/modelado.py) contra dos variantes con una variable de lluvia disponible
antes del despacho: un pronóstico imperfecto y la lluvia exacta (techo ideal).
La comparación se hace con la MISMA carga de alertas: el número de alertas que
genera el modelo base con el umbral oficial (0,15) en la prueba temporal.

Límite importante: el efecto de la lluvia depende del peso que le asigna el
generador sintético (src/generador_dataset.py). El resultado sirve para
ilustrar el análisis costo-beneficio de una fuente externa, no para estimar el
beneficio real del clima. Con datos reales debe repetirse el experimento.

Uso (desde la raíz del repositorio):
    python -m src.experimento_clima                 # 5 semillas, 1.050.000 filas
    python -m src.experimento_clima --semillas 3 --n 300000
Salida: output/resultados/clima/clima_sensibilidad.csv y .json
"""
from __future__ import annotations

import argparse
import inspect
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder
from xgboost import XGBClassifier

from src import generador_dataset
from src.modelado import dividir_temporalmente
from src.pipeline_datos import (
    CATEGORICAS, DERIVADAS, OBJETIVO, PREDICTORES, generar_caracteristicas,
)

UMBRAL_OFICIAL = 0.15
ACIERTO_PRONOSTICO = 0.80   # P(pronóstico=lluvia | llovió), supuesto
FALSA_ALARMA = 0.05         # P(pronóstico=lluvia | no llovió), supuesto
SALIDA = Path("output/resultados/clima")
VARIANTES = {
    "base": [],
    "pronostico_80": ["pron_lluvia"],
    "lluvia_exacta": ["hay_lluvia"],
}


def generar_con_lluvia(n: int, semilla: int) -> pd.DataFrame:
    """Reutiliza el generador oficial y expone la lluvia simulada.

    No modifica src/generador_dataset.py: toma su código fuente y agrega una
    columna al final, sin cambiar el orden de uso del generador aleatorio, de
    modo que los demás datos son idénticos a los del pipeline oficial.
    """
    fuente = inspect.getsource(generador_dataset)
    objetivo = "    df['retraso'] = retraso\n"
    if objetivo not in fuente:
        raise RuntimeError("El generador cambió: actualizar experimento_clima.py")
    ns: dict = {}
    exec(fuente.replace(objetivo, objetivo + "    df['hay_lluvia'] = hay_lluvia\n"), ns)
    return ns["generar_dataset"](n, semilla)


def agregar_pronostico(df: pd.DataFrame, semilla: int) -> pd.DataFrame:
    rng = np.random.default_rng(semilla + 1000)
    u = rng.random(len(df))
    llueve = df["hay_lluvia"].to_numpy() == 1
    df = df.copy()
    df["pron_lluvia"] = np.where(llueve, u < ACIERTO_PRONOSTICO, u < FALSA_ALARMA).astype(int)
    return df


def modelo(extra: list[str], semilla: int) -> Pipeline:
    numericas = [c for c in PREDICTORES + DERIVADAS if c not in CATEGORICAS] + extra
    prep = ColumnTransformer([
        ("num", SimpleImputer(strategy="median", add_indicator=True), numericas),
        ("cat", OneHotEncoder(handle_unknown="ignore"), CATEGORICAS),
    ])
    xgb = XGBClassifier(
        n_estimators=200, max_depth=5, learning_rate=0.06, subsample=0.8,
        colsample_bytree=0.85, tree_method="hist", n_jobs=-1,
        random_state=semilla, eval_metric="logloss",
    )
    return Pipeline([("prep", prep), ("modelo", xgb)])


def ejecutar_semilla(n: int, semilla: int) -> list[dict]:
    df = agregar_pronostico(generar_con_lluvia(n, semilla), semilla)
    df = generar_caracteristicas(df)
    train, _, test = dividir_temporalmente(df)
    y = test[OBJETIVO].to_numpy()
    filas, k = [], None
    for nombre, extra in VARIANTES.items():
        cols = PREDICTORES + DERIVADAS + extra
        m = modelo(extra, semilla).fit(train[cols], train[OBJETIVO])
        p = m.predict_proba(test[cols])[:, 1]
        if k is None:  # carga de alertas del modelo base con el umbral oficial
            k = int((p >= UMBRAL_OFICIAL).sum())
        top = np.argsort(-p)[:k]
        filas.append({
            "semilla": semilla, "variante": nombre, "alertas": k,
            "roc_auc": roc_auc_score(y, p), "pr_auc": average_precision_score(y, p),
            "recall": y[top].sum() / y.sum(), "precision": y[top].mean(),
        })
    return filas


def principal(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--semillas", type=int, default=5)
    ap.add_argument("--n", type=int, default=1_050_000)
    a = ap.parse_args(argv)
    filas = []
    for s in range(42, 42 + a.semillas):
        filas += ejecutar_semilla(a.n, s)
        print(f"semilla {s} lista")
    tabla = pd.DataFrame(filas)
    base = tabla[tabla.variante == "base"].set_index("semilla")["recall"]
    tabla["mejora_recall_pp"] = [
        100 * (r.recall - base[r.semilla]) for r in tabla.itertuples()
    ]
    resumen = (tabla.groupby("variante", sort=False)
               .agg(roc_auc=("roc_auc", "mean"), pr_auc=("pr_auc", "mean"),
                    recall_medio=("recall", "mean"), recall_min=("recall", "min"),
                    recall_max=("recall", "max"), mejora_pp_media=("mejora_recall_pp", "mean"),
                    mejora_pp_min=("mejora_recall_pp", "min"),
                    mejora_pp_max=("mejora_recall_pp", "max")).round(4))
    SALIDA.mkdir(parents=True, exist_ok=True)
    tabla.round(4).to_csv(SALIDA / "clima_sensibilidad.csv", index=False)
    (SALIDA / "clima_sensibilidad.json").write_text(json.dumps({
        "n_filas": a.n, "semillas": a.semillas, "umbral_base": UMBRAL_OFICIAL,
        "acierto_pronostico": ACIERTO_PRONOSTICO, "falsa_alarma": FALSA_ALARMA,
        "resumen": resumen.reset_index().to_dict(orient="records"),
        "nota": "Efecto dependiente del peso de la lluvia en el generador sintético.",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(resumen.to_string())


if __name__ == "__main__":
    principal()
