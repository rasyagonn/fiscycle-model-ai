"""Targeted two-stage change/magnitude forecast candidate."""
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


class ChangeMagnitude:
    def fit(self,x,y):
        changed = np.abs(y)>max(float(np.quantile(np.abs(y),.70)),1e-9)
        self.gate = self.magnitude = None
        if changed.sum()>=50 and (~changed).sum()>=50:
            self.gate = make_pipeline(SimpleImputer(keep_empty_features=True),StandardScaler(),LogisticRegression(C=.25,max_iter=600)).fit(x,changed)
            self.magnitude = HistGradientBoostingRegressor(loss='absolute_error',max_iter=48,max_leaf_nodes=10,
                                                          min_samples_leaf=25,early_stopping=False,random_state=42).fit(x.loc[changed],y.loc[changed])
        return self

    def predict(self,x):
        if self.gate is None:
            return np.zeros(len(x))
        probability = self.gate.predict_proba(x)[:,1]
        return np.where(probability>=.5,probability*self.magnitude.predict(x),0.)
