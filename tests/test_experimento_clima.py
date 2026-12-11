import numpy as np
from src.experimento_clima import agregar_pronostico, generar_con_lluvia


def test_lluvia_expuesta_y_datos_identicos_al_generador_oficial():
    from src.generador_dataset import generar_dataset
    oficial = generar_dataset(2000, 7)
    df = generar_con_lluvia(2000, 7)
    assert "hay_lluvia" in df.columns and "hay_lluvia" not in oficial.columns
    assert df.drop(columns="hay_lluvia").equals(oficial)


def test_pronostico_es_binario_y_reproducible():
    df = generar_con_lluvia(5000, 1)
    a, b = agregar_pronostico(df, 1), agregar_pronostico(df, 1)
    assert set(np.unique(a["pron_lluvia"])) <= {0, 1}
    assert a["pron_lluvia"].equals(b["pron_lluvia"])
